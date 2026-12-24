"""LaTeX equations as MathML, which browsers typeset by themselves.

It covers the notation that :mod:`stockflow.symbolic` writes. MathML needs no script, font or
network, keeps the text selectable and readable by screen readers, and follows the colours of the
page.
"""

from __future__ import annotations

import re
from html import escape

_TOKEN = re.compile(r"\\[A-Za-z]+\*?|\\.|\d+(?:\.\d+)?|\s+|.", re.DOTALL)
_GREEK_NAMES = """
alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau
upsilon phi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega
"""
_GREEK = dict(zip(_GREEK_NAMES.split(), "αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ", strict=True))
_LETTERS = {**_GREEK, "varepsilon": "ε", "varphi": "φ", "infty": "∞", "ell": "ℓ", "partial": "∂"}
_OPERATORS = {
    "cdot": "⋅", "times": "×", "div": "÷", "pm": "±", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "ne": "≠", "neq": "≠", "lt": "<", "gt": ">", "approx": "≈", "sim": "∼", "to": "→",
    "rightarrow": "→", "land": "∧", "wedge": "∧", "lor": "∨", "vee": "∨", "lnot": "¬", "neg": "¬",
    "in": "∈", "ldots": "…", "dots": "…", "cdots": "⋯", "colon": ":", "mid": "|", "bmod": "mod",
    "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉", "lvert": "|", "rvert": "|",
    "langle": "⟨", "rangle": "⟩", "{": "{", "}": "}", "|": "‖",
}  # fmt: skip
_LARGE = {"sum": "∑", "prod": "∏", "int": "∫"}
_FUNCTIONS = {
    "exp", "ln", "log", "sin", "cos", "tan", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh",
    "min", "max", "gcd", "lim", "mod", "sgn",
}  # fmt: skip
_SPACES = {"quad": "1em", "qquad": "2em", ",": "0.17em", ":": "0.22em", ";": "0.28em", " ": "0.3em",
           "~": "0.3em", "!": "-0.17em"}  # fmt: skip
_TEXT = {"text", "mathrm", "operatorname", "mathit", "mathbf", "mathsf", "mathtt", "textit"}
_IGNORED = {"displaystyle", "textstyle", "limits", "nolimits", "big", "Big", "bigl", "bigr"}


class _Unknown(ValueError):
    """Notation that this module does not know."""


def to_mathml(latex: str) -> str | None:
    """A ``<math>`` element, or None if the text uses notation that is not covered."""
    try:
        reader = _Reader(latex)
        body = reader.row(set())
        if reader.tokens:
            return None
    except (_Unknown, IndexError, RecursionError):
        return None
    return f'<math displaystyle="true">{body}</math>'


class _Reader:
    """Recursive descent over the tokens. All text passes through :func:`html.escape`."""

    def __init__(self, latex: str) -> None:
        self.tokens = _TOKEN.findall(latex)[::-1]  # the next one is last

    def peek(self) -> str:
        return self.tokens[-1] if self.tokens else ""

    def skip(self) -> None:
        while self.peek().isspace():
            self.tokens.pop()

    def row(self, stop: set[str]) -> str:
        """Everything up to one of ``stop``, which is left in place."""
        parts: list[str] = []
        self.skip()
        while self.tokens and self.peek() not in stop:
            parts.append(self.scripted())
            self.skip()
        return f"<mrow>{''.join(parts)}</mrow>"

    def scripted(self) -> str:
        token = self.peek()
        base = "<mrow></mrow>" if token in ("^", "_") else self.atom()
        below = above = ""
        primes = 0
        while True:
            self.skip()
            if self.peek() == "'":
                self.tokens.pop()
                primes += 1
            elif self.peek() in ("^", "_"):
                if self.tokens.pop() == "^":
                    above = self.argument()
                else:
                    below = self.argument()
            else:
                break
        if primes:
            above = f"<mrow><mo>{'′' * primes}</mo>{above}</mrow>"
        large = token[1:] in _LARGE
        if below and above:
            tag = "munderover" if large else "msubsup"
            return f"<{tag}>{base}{below}{above}</{tag}>"
        if below or above:
            tag = ("munder" if below else "mover") if large else ("msub" if below else "msup")
            return f"<{tag}>{base}{below or above}</{tag}>"
        return base

    def argument(self) -> str:
        self.skip()
        if self.peek() == "{":
            self.tokens.pop()
            body = self.row({"}"})
            self.tokens.pop()
            return body
        return self.atom()

    def plain(self) -> str:
        """The braces of ``\\text{...}``, as text."""
        self.skip()
        if self.tokens.pop() != "{":
            raise _Unknown
        found, depth = "", 1
        while True:
            token = self.tokens.pop()
            depth += {"{": 1, "}": -1}.get(token, 0)
            if not depth:
                return found
            if token.startswith("\\"):
                if token[1:].isalpha():
                    raise _Unknown
                token = token[1:]
            elif token in "{}":
                continue
            found += token

    def delimiter(self) -> str:
        self.skip()
        token = self.tokens.pop()
        if token.startswith("\\"):
            token = _OPERATORS.get(token[1:], "")
            if not token:
                raise _Unknown
        return "" if token == "." else f'<mo stretchy="true">{escape(token)}</mo>'

    def atom(self) -> str:
        self.skip()
        token = self.tokens.pop()
        if token == "{":
            body = self.row({"}"})
            self.tokens.pop()
            return body
        if token in ("}", "&", "\\\\", "$", "#", "%"):
            raise _Unknown
        if token[0].isdigit():
            return f"<mn>{token}</mn>"
        if token[0] != "\\":
            if token.isalpha():
                return f"<mi>{escape(token)}</mi>"
            sign = {"-": "−", "*": "∗"}.get(token, token)
            fixed = ' stretchy="false"' if token in "()[]|" else ""
            return f"<mo{fixed}>{escape(sign)}</mo>"
        return self.command(token[1:])

    def command(self, name: str) -> str:
        if name in _TEXT:
            text = escape(self.plain())
            if name == "text":
                return f"<mtext>{text.replace(' ', chr(160))}</mtext>"
            return f'<mi mathvariant="normal">{text}</mi>'
        if name in ("frac", "dfrac", "tfrac"):
            return f"<mfrac>{self.argument()}{self.argument()}</mfrac>"
        if name == "sqrt":
            self.skip()
            if self.peek() == "[":
                self.tokens.pop()
                order = self.row({"]"})
                self.tokens.pop()
                return f"<mroot>{self.argument()}{order}</mroot>"
            return f"<msqrt>{self.argument()}</msqrt>"
        if name == "left":
            start = self.delimiter()
            body = self.row({"\\right"})
            self.tokens.pop()
            return f"<mrow>{start}{body}{self.delimiter()}</mrow>"
        if name == "begin":
            return self.environment(self.plain())
        if name in _SPACES:
            return f'<mspace width="{_SPACES[name]}"></mspace>'
        if name in _IGNORED:
            return ""
        if name in _FUNCTIONS:
            return f'<mi mathvariant="normal">{name}</mi>'
        if name in _LETTERS:
            return f"<mi>{_LETTERS[name]}</mi>"
        if name in _LARGE:
            return f'<mo movablelimits="false">{_LARGE[name]}</mo>'
        if name in _OPERATORS:
            return f"<mo>{escape(_OPERATORS[name])}</mo>"
        if name in ("_", "%", "$", "&", "#"):
            return f"<mi>{escape(name)}</mi>"
        raise _Unknown

    def environment(self, name: str) -> str:
        if name == "array":
            self.plain()  # the alignment of the columns
        elif name not in ("cases", "matrix", "pmatrix", "bmatrix"):
            raise _Unknown
        rows: list[list[str]] = [[]]
        while True:
            rows[-1].append(self.row({"&", "\\\\", "\\end"}))
            token = self.tokens.pop()
            if token == "\\end":
                break
            if token == "\\\\":
                rows.append([])
        if self.plain() != name:
            raise _Unknown
        cell = '<mtd style="text-align:left">{}</mtd>'
        cells = "".join(f"<mtr>{''.join(map(cell.format, row))}</mtr>" for row in rows)
        start, end = {"cases": ("{", ""), "pmatrix": ("(", ")"), "bmatrix": ("[", "]")}.get(
            name, ("", "")
        )
        left = f'<mo stretchy="true">{start}</mo>' if start else ""
        right = f'<mo stretchy="true">{end}</mo>' if end else ""
        return f"<mrow>{left}<mtable>{cells}</mtable>{right}</mrow>"
