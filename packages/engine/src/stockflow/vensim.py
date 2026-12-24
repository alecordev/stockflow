"""Convert Vensim text models (.mdl) to Stockflow documents."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import Issue, ModelError
from .expressions import RESERVED
from .loader import build_model
from .schema import IDENTIFIER, Model

_SKETCH = re.compile(r"\\\\\\---///")
_TOKEN = re.compile(
    r"""\s*(?:
      (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
    | (?P<quoted>"(?:[^"\\]|\\.)*")
    | (?P<logic>:[A-Za-z ]+:)
    | (?P<name>[^\W\d](?:[\w$']|[ \t\n]+(?=[\w$']))*)
    | (?P<op><>|<=|>=|:=|[-+*/^()\[\],;=<>!])
    )""",
    re.VERBOSE,
)

_RENAMED = {
    "abs": "abs", "sqrt": "sqrt", "exp": "exp", "ln": "ln", "sin": "sin", "cos": "cos",
    "tan": "tan", "arcsin": "arcsin", "arccos": "arccos", "arctan": "arctan", "min": "min",
    "max": "max", "modulo": "mod", "integer": "integer", "quantum": "quantum", "zidz": "zidz",
    "xidz": "xidz", "step": "step", "pulse": "pulse", "pulse train": "pulse_train",
    "ramp": "ramp", "smooth": "smooth", "smoothi": "smooth_i", "smooth3": "smooth3",
    "smooth3i": "smooth3_i", "delay1": "delay1", "delay1i": "delay1_i", "delay3": "delay3",
    "delay3i": "delay3_i", "delay fixed": "delay_fixed", "sample if true": "sample_if_true",
    "trend": "trend", "forecast": "forecast", "initial": "initial", "sum": "sum", "prod": "prod",
    "vmin": "vmin", "vmax": "vmax", "active initial": "active_initial",
}  # fmt: skip
_CLOCK = {
    "time": "time", "time step": "time_step", "initial time": "initial_time",
    "final time": "final_time",
}  # fmt: skip


class _Unsupported(Exception):
    """A construct that has no equivalent; the message explains it."""


@dataclass(slots=True)
class Conversion:
    model: Model
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _Equation:
    name: str  # original spelling
    subscripts: list[str]
    operator: str  # "=", "==", ":=", ":", "(" for lookups, "" for data variables
    body: str
    unit: str
    doc: str
    bounds: list[float] | None


def _key(name: str) -> str:
    return " ".join(name.strip().strip('"').replace("_", " ").lower().split())


def _plain(text: str) -> str:
    """Letters without accents: "población" becomes "poblacion"."""
    parts = unicodedata.normalize("NFKD", text)
    return "".join(c for c in parts if not unicodedata.combining(c))


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def convert(text: str, name: str) -> Conversion:
    """Convert the text of an .mdl file. ``name`` becomes the slug and title."""
    return _Converter(text, name).convert()


def convert_file(path: str | Path) -> Conversion:
    path = Path(path)
    return convert(decode(path.read_bytes()), path.stem)


class _Converter:
    def __init__(self, text: str, name: str) -> None:
        self.text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.title = name
        self.warnings: list[str] = []
        self.ids: dict[str, str] = {}  # normalised Vensim name -> identifier
        self.used: dict[str, int] = {}  # identifier -> last number appended to it
        self.labels: dict[str, str] = {}
        self.dimensions: dict[str, list[str]] = {}
        self.data: dict[str, Any] = {
            s: {}
            for s in (
                "dimensions",
                "constants",
                "stocks",
                "flows",
                "auxiliaries",
                "lookups",
                "data",
            )
        }
        self.dims: dict[str, list[str]] = {}
        self.inline = 0

    # -- reading -----------------------------------------------------------------------

    def equations(self) -> list[_Equation]:
        body = _SKETCH.split(self.text, maxsplit=1)[0]
        body = re.sub(r"^\{UTF-8\}", "", body)
        body = re.sub(r"\\[ \t]*\n[ \t]*", "", body)  # continued lines
        if re.search(r":MACRO:", body, re.IGNORECASE):
            self.warnings.append("macros are not supported and were skipped")
            body = _without(body, ":MACRO:", ":END OF MACRO:", "")
        found = []
        for block in _split(body, "|"):
            parts = _split(block, "~")
            head = parts[0].strip()
            if not head or head.startswith("*"):
                continue
            unit = parts[1].strip() if len(parts) > 1 else ""
            doc = " ".join(" ".join(parts[2:]).replace("\\!", "").split())
            equation = self.split_equation(head, unit, doc)
            if equation is not None:
                found.append(equation)
        return found

    def split_equation(self, head: str, unit: str, doc: str) -> _Equation | None:
        # Single blanks: the pattern below would try every way to share a long run of them.
        head = " ".join(_without(head, r"\{", r"\}", " ").split())
        pattern = (
            r'\s*("(?:[^"\\]|\\.)*"|[^=:(\[<]+?)\s*(\[[^\]]*\])?\s*(?::[A-Z]+:)?\s*(==|:=|=|:|\(|$)'
        )
        match = re.match(pattern, head)
        if match is None:
            self.warnings.append(f"skipped an equation that could not be read: {head[:60]!r}")
            return None
        name, subscripts, operator = match.groups()
        bounds = None
        if unit.endswith("]") and "[" in unit:
            unit, _, limits = unit[:-1].rpartition("[")
            unit = unit.strip()
            try:
                bounds = [float(v) for v in limits.split(",")]
            except ValueError:
                bounds = None  # open ranges such as [0,?]
            if bounds is not None and not (len(bounds) in (2, 3) and bounds[0] < bounds[1]):
                bounds = None
        return _Equation(
            " ".join(name.strip('" \t\n').split()),
            [s.strip() for s in subscripts[1:-1].split(",")] if subscripts else [],
            operator,
            head[match.end() :].strip(),
            unit,
            doc,
            bounds,
        )

    def identifier(self, name: str) -> str:
        key = _key(name)
        if key not in self.ids:
            text = re.sub(r"\W+", "_", _plain(key), flags=re.ASCII).strip("_") or "variable"
            if text[0].isdigit():
                text = f"n_{text}"
            if text in RESERVED or not _usable(text):
                text += "_value"
            base = text
            while text in self.used:
                self.used[base] += 1
                text = f"{base}_{self.used[base]}"
            self.used[text] = 1
            self.ids[key] = text
        return self.ids[key]

    # -- building ----------------------------------------------------------------------

    def convert(self) -> Conversion:
        equations = self.equations()
        control = {
            _key(e.name): e for e in equations if _key(e.name) in {*_CLOCK, "saveper"} - {"time"}
        }
        variables = [e for e in equations if _key(e.name) not in {*_CLOCK, "saveper"}]
        for equation in variables:
            if equation.operator == ":" and not equation.subscripts:
                elements = [self.identifier(v) for v in equation.body.split("->")[0].split(",")]
                self.dimensions[self.identifier(equation.name)] = elements
        self.data["dimensions"] = self.dimensions
        variables = [e for e in variables if e.operator != ":"]
        for equation in variables:
            identifier = self.identifier(equation.name)
            self.labels[identifier] = equation.name
            self.dims.setdefault(identifier, self.dims_for(equation))
        seen: set[str] = set()
        for equation in variables:
            identifier = self.identifier(equation.name)
            if identifier in seen:
                self.warnings.append(
                    f"'{equation.name}' has several equations for parts of an array; "
                    "only the first was used"
                )
                continue
            seen.add(identifier)
            try:
                self.variable(identifier, equation)
            except _Unsupported as error:
                self.warnings.append(f"'{equation.name}': {error}; replaced by 0, please review")
                self.data["constants"][identifier] = {
                    **self.common(identifier, equation),
                    "value": 0,
                }
        self.promote_flows()

        slug = re.sub(r"[^a-z0-9]+", "-", _plain(self.title.lower())).strip("-") or "model"
        document: dict[str, Any] = {
            "version": 1,
            "name": slug,
            "title": self.title.replace("_", " ").strip() or slug,
            "description": "Converted from a Vensim model.",
            "tags": ["vensim"],
            "time": self.time(control),
            **{section: items for section, items in self.data.items() if items},
            "layout": self.layout(),
        }
        stocks = list(self.data["stocks"])
        if stocks:
            document["charts"] = [
                {"title": self.labels[s], "kind": "line", "y": [s]} for s in stocks[:6]
            ]
        return Conversion(build_model(document), self.warnings)

    def dims_for(self, equation: _Equation) -> list[str]:
        dims = []
        for subscript in equation.subscripts:
            identifier = self.identifier(subscript.rstrip("!"))
            if identifier in self.dimensions:
                dims.append(identifier)
                continue
            owner = next((d for d, e in self.dimensions.items() if identifier in e), None)
            if owner is None:
                self.warnings.append(f"unknown subscript '{subscript}' in '{equation.name}'")
            else:
                dims.append(owner)
        return dims

    def common(self, identifier: str, equation: _Equation) -> dict[str, Any]:
        item: dict[str, Any] = {}
        if self.labels[identifier] != identifier.replace("_", " "):
            item["label"] = self.labels[identifier]
        if equation.unit:
            item["unit"] = equation.unit
        if equation.doc:
            item["doc"] = equation.doc
        if self.dims[identifier]:
            item["dims"] = self.dims[identifier]
        return item

    def variable(self, identifier: str, equation: _Equation) -> None:
        common = self.common(identifier, equation)
        if equation.operator == "(":
            common.pop("dims", None)
            self.data["lookups"][identifier] = {**common, "points": _points(equation.body)}
            return
        if equation.operator == "":
            raise _Unsupported("the variable has no equation or reads an external file")
        body = equation.body
        try:
            constant: Any = float(body)
        except ValueError:
            constant = self.array_constant(identifier, body)
        if constant is not None:
            bounds = {"range": equation.bounds} if equation.bounds else {}
            self.data["constants"][identifier] = {**common, "value": constant, **bounds}
            return
        if re.match(r"GET\s+(XLS|DIRECT|123|VDF)\b", body, re.IGNORECASE):
            raise _Unsupported("it reads an external file; add the values to the data section")
        parser = _Parser(self, body)
        if parser.peek_name() in ("integ", "integral"):
            parser.next()
            parser.expect("(")
            net = parser.expression()
            parser.expect(",")
            initial = parser.expression()
            parser.expect(")")
            parser.end()
            self.data["stocks"][identifier] = {**common, "initial": initial, "net_flow": net}
            return
        text = parser.expression()
        parser.end()
        self.data["auxiliaries"][identifier] = {**common, "equation": text}

    def array_constant(self, identifier: str, body: str) -> list[Any] | None:
        if not self.dims[identifier] or not re.fullmatch(r"[-+\d.eE,;\s]+", body):
            return None
        rows = [
            [float(v) for v in row.split(",") if v.strip()]
            for row in body.split(";")
            if row.strip()
        ]
        return rows[0] if len(self.dims[identifier]) == 1 else rows

    def lookup(self, owner: str, points: list[list[float]]) -> str:
        self.inline += 1
        identifier = self.identifier(f"{owner or 'lookup'} table {self.inline}")
        self.labels[identifier] = identifier.replace("_", " ")
        self.data["lookups"][identifier] = {"points": points}
        return identifier

    def promote_flows(self) -> None:
        """Turn `a + b - c` net flows into named inflows and outflows."""
        auxiliaries, flows = self.data["auxiliaries"], self.data["flows"]
        chosen: dict[str, None] = {}
        for name, stock in self.data["stocks"].items():
            terms = _flow_terms(stock["net_flow"])
            if terms is None:
                continue
            named = [t.split("[")[0] for _, t in terms]
            suffix = f"[{', '.join(self.dims[name])}]" if self.dims[name] else ""
            usable = all(
                n in auxiliaries and self.dims[n] == self.dims[name] and t == n + suffix
                for n, (_, t) in zip(named, terms, strict=True)
            )
            if not usable or len(set(named)) != len(named):
                continue
            del stock["net_flow"]
            stock["inflows"] = [n for n, (s, _) in zip(named, terms, strict=True) if s == "+"]
            stock["outflows"] = [n for n, (s, _) in zip(named, terms, strict=True) if s == "-"]
            chosen.update(dict.fromkeys(named))
        for name in chosen:
            flows[name] = auxiliaries.pop(name)

    def time(self, control: dict[str, _Equation]) -> dict[str, Any]:
        def read(key: str, default: float) -> float:
            equation = control.get(key)
            if equation is None:
                return default
            if _key(equation.body) == "time step":
                return step
            try:
                value = float(equation.body)
            except ValueError:
                value = math.nan
            if not math.isfinite(value) or (key == "time step" and value <= 0):
                self.warnings.append(f"{key.upper()} is not a usable number; using {default:g}")
                return default
            return value

        step = 1.0
        step = read("time step", 1.0)
        start = read("initial time", 0.0)
        stop = read("final time", start + 100)
        save = read("saveper", step)
        steps = max(1, round((stop - start) / step))
        if abs(steps * step - (stop - start)) > 1e-6 * step * steps:
            step = (stop - start) / steps
            self.warnings.append(f"time step adjusted to {step:g} so that it divides the run")
        ratio = max(1, round(save / step))
        spec: dict[str, Any] = {"start": start, "stop": stop, "step": step}
        if ratio > 1:
            spec["save_step"] = ratio * step
        unit = next((e.unit for e in control.values() if e.unit), "")
        integration = re.search(r"^15:\d+,\d+,\d+,(\d)", self.text, re.MULTILINE)
        methods = {"1": "rk4", "2": "euler", "3": "rk4", "4": "rk4", "5": "rk4"}
        method = methods.get(integration.group(1), "euler") if integration else "euler"
        return {**spec, "unit": unit, "method": method}

    def layout(self) -> dict[str, list[float]]:
        """Positions of variables in the first sketch view that shows each of them."""
        sketch = _SKETCH.split(self.text, maxsplit=1)
        places: dict[str, list[float]] = {}
        if len(sketch) < 2:
            return places
        view = 0
        known = {
            i for section in ("stocks", "flows", "auxiliaries", "constants", "lookups", "data")
            for i in self.data[section]
        }  # fmt: skip
        for line in sketch[1].splitlines():
            if line.startswith("*"):
                view += 1
            match = re.match(r'10,\d+,("(?:[^"\\]|\\.)*"|[^,]*),(-?\d+),(-?\d+),', line)
            if match is None:
                continue
            identifier = self.ids.get(_key(match.group(1)))
            if identifier is not None and identifier in known and identifier not in places:
                # Views are stacked so that they do not overlap in a single diagram.
                y = float(match.group(3)) + max(0, view - 1) * 900
                places[identifier] = [float(match.group(2)), y]
        return places


def _usable(text: str) -> bool:
    import keyword

    return bool(IDENTIFIER.match(text)) and not keyword.iskeyword(text)


def _split(text: str, separator: str) -> list[str]:
    """Split outside double quotes that close on the same line."""
    pattern = re.compile(rf'"[^"\n]*"|{re.escape(separator)}')
    parts, start = [], 0
    for match in pattern.finditer(text):
        if match.group() == separator:
            parts.append(text[start : match.start()])
            start = match.end()
    parts.append(text[start:])
    return parts


def _without(text: str, opening: str, closing: str, instead: str) -> str:
    """Replace each passage from ``opening`` to the next ``closing``, in a single pass."""
    parts, start, begin = [], 0, None
    for match in re.finditer(rf"({opening})|{closing}", text, re.IGNORECASE):
        if match[1] and begin is None:
            begin = match.start()
        elif not match[1] and begin is not None:
            parts.append(text[start:begin])
            start, begin = match.end(), None
    return instead.join([*parts, text[start:]])


def _points(text: str) -> list[list[float]]:
    """Read `[(0,0)-(2,1)],(0,0),(1,0.5))` or the older `x1,x2,y1,y2)` form."""
    text = " ".join(text.split())
    if text.startswith("["):
        text = text.partition("]")[2].lstrip(" ,")
    number = r"\s*([-+]?(?:\d++(?:\.\d*+)?|\.\d++)(?:[eE][-+]?\d++)?)\s*"
    pairs = re.findall(rf"\({number},{number}\)", text)
    if pairs:
        points = [[float(x), float(y)] for x, y in pairs]
    else:
        values = [float(v) for v in re.findall(number, text)]
        half = len(values) // 2
        points = [[x, y] for x, y in zip(values[:half], values[half:], strict=False)]
    if not points:
        raise _Unsupported("the lookup has no points")
    return sorted(points, key=lambda p: p[0])


def _flow_terms(text: str) -> list[tuple[str, str]] | None:
    """Split `a + b - c`; None when the expression is anything more than that."""
    word = r"[A-Za-z_]\w*(?:\[[\w, ]+\])?"
    if not re.fullmatch(rf"\s*[-+]?\s*{word}(?:\s*[-+]\s*{word})*\s*", text):
        return None
    return [(s or "+", t) for s, t in re.findall(rf"([-+]?)\s*({word})", text)]


class _Parser:
    """Recursive-descent parser that writes the equation in Stockflow syntax."""

    def __init__(self, owner: _Converter, text: str) -> None:
        self.owner = owner
        self.tokens: list[tuple[str, str]] = []
        position = 0
        text = text.rstrip()
        while position < len(text):
            match = _TOKEN.match(text, position)
            if match is None or match.lastgroup is None:
                raise _Unsupported(f"cannot read {text[position : position + 20]!r}")
            self.tokens.append((match.lastgroup, match.group(match.lastgroup)))
            position = match.end()
        self.at = 0

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")

    def peek_name(self) -> str:
        kind, text = self.peek()
        return _key(text) if kind == "name" else ""

    def next(self) -> tuple[str, str]:
        token = self.peek()
        self.at += 1
        return token

    def accept(self, *options: str) -> str | None:
        kind, text = self.peek()
        text = text.upper() if kind == "logic" else text
        if kind in ("op", "logic") and text in options:
            self.at += 1
            return text
        return None

    def expect(self, symbol: str) -> None:
        if not self.accept(symbol):
            raise _Unsupported(f"expected '{symbol}' before '{self.peek()[1] or 'the end'}'")

    def end(self) -> None:
        if self.peek()[0] != "end":
            raise _Unsupported(f"unexpected '{self.peek()[1]}'")

    def binary(self, operators: dict[str, str], inner: Callable[[], str]) -> str:
        text = inner()
        while symbol := self.accept(*operators):
            text = f"{text} {operators[symbol]} {inner()}"
        return text

    def expression(self) -> str:
        return self.binary({":OR:": "or"}, self.conjunction)

    def conjunction(self) -> str:
        return self.binary({":AND:": "and"}, self.negation)

    def negation(self) -> str:
        return f"not {self.negation()}" if self.accept(":NOT:") else self.comparison()

    def comparison(self) -> str:
        operators = {"=": "==", "<>": "!=", "<": "<", ">": ">", "<=": "<=", ">=": ">="}
        return self.binary(operators, self.sum)

    def sum(self) -> str:
        return self.binary({"+": "+", "-": "-"}, self.product)

    def product(self) -> str:
        return self.binary({"*": "*", "/": "/"}, self.unary)

    def unary(self) -> str:
        if self.accept("-"):
            return f"-{self.unary()}"
        if self.accept("+"):
            return self.unary()
        base = self.primary()
        return f"{base} ** {self.unary()}" if self.accept("^") else base

    def arguments(self) -> list[str]:
        self.expect("(")
        if self.accept(")"):
            return []
        values = [self.expression()]
        while self.accept(","):
            values.append(self.expression())
        self.expect(")")
        return values

    def primary(self) -> str:
        kind, text = self.next()
        if kind == "number":
            return text
        if kind == "op" and text == "(":
            inner = self.expression()
            self.expect(")")
            return f"({inner})"
        if kind not in ("name", "quoted"):
            raise _Unsupported(f"unexpected '{text or 'end of equation'}'")
        key = _key(text)
        if self.peek() == ("op", "(") and key not in self.owner.ids:
            return self.function(key)
        if key in _CLOCK:
            return _CLOCK[key]
        if key not in self.owner.ids:
            raise _Unsupported(f"unknown name '{text}'")
        identifier = self.owner.ids[key]
        if self.peek() == ("op", "("):
            args = self.arguments()
            if len(args) != 1:
                raise _Unsupported(f"lookup '{text}' needs one input")
            return f"{identifier}({args[0]})"
        if self.accept("["):
            parts = []
            while True:
                name = self.next()[1]
                part = self.owner.ids.get(_key(name))
                if part is None:
                    raise _Unsupported(f"unknown subscript '{name}'")
                parts.append(":" if self.accept("!") else part)
                if not self.accept(","):
                    break
            self.expect("]")
            return f"{identifier}[{', '.join(parts)}]"
        return identifier

    def function(self, key: str) -> str:
        if key == "with lookup":
            return self.with_lookup()
        if key == "a function of":
            raise _Unsupported("the equation was never written (A FUNCTION OF)")
        args = self.arguments()
        if key == "if then else" and len(args) == 3:
            return f"if_then_else({', '.join(args)})"
        if key == "game" and len(args) == 1:
            return args[0]
        if key == "log" and len(args) == 2:
            return f"(ln({args[0]}) / ln({args[1]}))"
        if key in ("smooth n", "delay n") and len(args) == 4:
            return f"{key.replace(' ', '_')}({', '.join(args)})"
        if key == "random 0 1":
            return "random_uniform(0, 1)"
        if key == "random uniform" and len(args) == 3:
            return f"random_uniform({args[0]}, {args[1]})"
        if key == "random normal" and len(args) == 5:
            return f"random_normal({', '.join(args[:4])})"
        if key in _RENAMED:
            return f"{_RENAMED[key]}({', '.join(args)})"
        raise _Unsupported(f"function {key.upper()} is not supported")

    def with_lookup(self) -> str:
        self.expect("(")
        value = self.expression()
        self.expect(",")
        depth, parts = 1, []
        while depth:
            kind, text = self.next()
            if kind == "end":
                raise _Unsupported("unfinished lookup")
            depth += {"(": 1, ")": -1}.get(text, 0) if kind == "op" else 0
            parts.append(text)
        body = "".join(parts[1:-1]) if parts[0] == "(" else "".join(parts)
        return f"{self.owner.lookup('inline', _points(body))}({value})"


def convert_bytes(data: bytes, filename: str) -> Conversion:
    """Convert an uploaded file. Binary .vmf files are rejected with a clear message."""
    if b"\x00" in data[:4096]:
        message = "this is a binary Vensim file; save it as a text model (.mdl) in Vensim first"
        raise ModelError([Issue("", message)])
    try:
        return convert(decode(data), Path(filename).stem)
    except (RecursionError, ArithmeticError) as error:
        message = f"the file holds an equation or a number that cannot be converted ({error})"
        raise ModelError([Issue("", message)]) from error
