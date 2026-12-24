"""Equations, equilibria and the import of LaTeX, compared with theory."""

import contextlib
import math
import time

import numpy as np
import pytest

from stockflow.compiler import compile_model
from stockflow.errors import ExpressionError, ModelError
from stockflow.expressions import PRODUCT, SUM, parse
from stockflow.loader import load
from stockflow.simulate import run
from stockflow.symbolic import (
    LatexWriter,
    _deadline,
    _OutOfTime,
    equations,
    equilibria,
    import_latex,
    name_latex,
    to_sympy,
)

# -- LaTeX ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("x", "x"),
        ("beta", r"\beta"),
        ("beta_1", r"\beta_{1}"),
        ("k_max", r"k_{\mathrm{max}}"),
        ("birth_rate", r"\mathrm{birth\_rate}"),
        ("lambda_", r"\lambda"),
    ],
)
def test_names(name, expected):
    assert name_latex(name) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("b + a", "b + a"),  # the order of the modeller stays
        ("a - (b - c)", r"a - \left(b - c\right)"),
        ("a - b - c", "a - b - c"),
        ("(a + b) * c", r"\left(a + b\right) \, c"),
        ("a * 2", r"a \cdot 2"),
        ("a / (b * c)", r"\frac{a}{b \, c}"),
        ("(a / b) ** 2", r"\left(\frac{a}{b}\right)^{2}"),
        ("-a ** 2", "-a^{2}"),
        ("(-a) ** 2", r"\left(-a\right)^{2}"),
        ("a - -b", r"a - \left(-b\right)"),
        ("sin(x) ** 2", r"\left(\sin\left(x\right)\right)^{2}"),
        ("1e-05 * x", r"1 \cdot 10^{-5} \cdot x"),
        ("a if x > 1 else b", r"\begin{cases} a & x > 1 \\ b & \text{otherwise} \end{cases}"),
        (
            "1 if x < 1 else 2 if x < 2 else 3",
            r"\begin{cases} 1 & x < 1 \\ 2 & x < 2 \\ 3 & \text{otherwise} \end{cases}",
        ),
        ("(a > b) * c", r"\left[a > b\right] \, c"),
        ("smooth(x, 3)", r"\operatorname{smooth}\left(x, 3\right)"),
    ],
)
def test_expressions(text, expected):
    assert LatexWriter()(parse(text)) == expected


def test_equations_of_every_example(examples):
    for path in [p for p in examples.iterdir() if p.suffix != ".md"]:
        compiled = compile_model(load(path))
        found = equations(compiled)
        assert [e["id"] for e in found] == list(compiled.model.variables())
        for item in found:
            assert set(item) == {"id", "label", "kind", "unit", "doc", "text", "latex"}
            assert item["latex"].count("{") == item["latex"].count("}")
            assert item["latex"].count(r"\left") == item["latex"].count(r"\right")


def test_arrays_appear_once_with_subscripts(examples):
    model = compile_model(load(examples / "regional-migration.yaml"))
    found = {e["id"]: e["latex"] for e in equations(model)}
    assert r"\frac{d}{dt} \mathrm{population}_{\mathrm{region}}" in found["population"]
    # The running index differs from the subscript of the variable.
    assert r"\sum_{\mathrm{region}'} \mathrm{attraction}_{\mathrm{region}'}" in found["arrivals"]


def test_stock_with_noise_and_floor(make):
    model = make(
        stocks={
            "x": {"initial": 5, "net_flow": "-x", "noise": "0.1 * x"},
            "y": {"initial": 1, "outflows": ["out"], "non_negative": True},
        },
        flows={"out": "1"},
    )
    found = {e["id"]: e["latex"] for e in equations(model)}
    assert found["x"] == r"\frac{d}{dt} x = -x + 0.1 \, x \cdot \frac{dW}{dt}, \quad x(0) = 5"
    assert found["y"].endswith(r"y \ge 0")


# -- SymPy ---------------------------------------------------------------------------------


def test_to_sympy():
    import sympy as sp

    symbols = {n: sp.Symbol(n) for n in "abcx"}

    def convert(text):
        return to_sympy(parse(text), symbols.__getitem__)

    a, b, x = symbols["a"], symbols["b"], symbols["x"]
    assert convert("0.1 * a + b ** 2") == a / 10 + b**2
    assert convert("ln(exp(1))") == 1
    assert convert("max(a, b)") == sp.Max(a, b)
    assert convert("a if x > 1 else b").subs({x: 2}) == a
    assert convert("(x > 1) + 1").subs({x: 2}) == 2
    assert convert("zidz(a, b)").subs({b: 0}) == 0
    assert convert("table(x)") == sp.Function("table")(x)
    many = parse("f(a, b, x)")
    many.func.id = SUM
    assert to_sympy(many, symbols.__getitem__) == a + b + x
    many.func.id = PRODUCT
    assert to_sympy(many, symbols.__getitem__) == a * b * x
    for text in ("9 ** 9 ** 9", "a / 0"):
        with pytest.raises(ExpressionError):
            convert(text)


def test_deadline_interrupts_code_that_swallows_exceptions():
    def work():
        return 1

    def stubborn():
        while True:
            with contextlib.suppress(Exception):
                work()

    begin = time.monotonic()
    with pytest.raises(_OutOfTime), _deadline(0.1):
        stubborn()
    assert time.monotonic() - begin < 2


# -- equilibria ----------------------------------------------------------------------------


def point_at(result, **values):
    for point in result["points"]:
        if all(point["values"][k] == pytest.approx(v, abs=1e-6) for k, v in values.items()):
            return point
    raise AssertionError(f"{values} not in {result['points']}")


def test_logistic_growth(make):
    model = make(
        constants={"r": 0.5, "K": 100},
        stocks={"N": {"initial": 1, "net_flow": "r * N * (1 - N / K)"}},
    )
    result = equilibria(model)
    assert len(result["points"]) == 2
    empty, full = point_at(result, N=0), point_at(result, N=100)
    assert (empty["stability"], full["stability"]) == ("unstable", "stable")
    assert empty["eigenvalues"][0]["real"] == pytest.approx(0.5)
    assert full["eigenvalues"][0]["real"] == pytest.approx(-0.5)
    assert full["exact"] == {"N": "K"}
    assert point_at(equilibria(model, {"K": 40}), N=40)["stability"] == "stable"


def test_lotka_volterra(make):
    a, b, c, d = 1.2, 0.03, 0.01, 0.8
    model = make(
        time={"stop": 20, "step": 0.01, "method": "rk4"},
        constants={"a": a, "b": b, "c": c, "d": d},
        stocks={
            "x": {"initial": 50, "net_flow": "a * x - b * x * y"},
            "y": {"initial": 20, "net_flow": "c * x * y - d * y"},
        },
    )
    result = equilibria(model)
    assert point_at(result, x=0, y=0)["stability"] == "saddle"
    centre = point_at(result, x=d / c, y=a / b)
    assert centre["stability"] == "neutral"
    assert centre["oscillating"]
    assert centre["period"] == pytest.approx(2 * math.pi / math.sqrt(a * d))
    assert centre["exact"] == {"x": r"\frac{d}{c}", "y": r"\frac{a}{b}"}


def test_damped_oscillator(make):
    w, z = 3.0, 0.2
    model = make(
        time={"stop": 10, "step": 0.01, "method": "rk4"},
        constants={"w": w, "z": z},
        stocks={
            "x": {"initial": 1, "net_flow": "v"},
            "v": {"initial": 0, "net_flow": "-w ** 2 * x - 2 * z * w * v"},
        },
    )
    (point,) = equilibria(model)["points"]
    assert point["stability"] == "stable"
    assert point["period"] == pytest.approx(2 * math.pi / (w * math.sqrt(1 - z**2)))
    assert point["eigenvalues"][0]["real"] == pytest.approx(-z * w)
    (free,) = equilibria(model, {"z": 0})["points"]
    assert free["stability"] == "neutral"
    assert free["period"] == pytest.approx(2 * math.pi / w)


def test_epidemic_keeps_the_population(make):
    """With loss of immunity: S = N g / b, and the zero of the conserved total does not count."""
    n, b, g, m = 1000, 0.5, 0.1, 0.05
    model = make(
        constants={"N": n, "b": b, "g": g, "m": m},
        stocks={
            "S": {"initial": "N - 1", "inflows": ["lost"], "outflows": ["infection"]},
            "I": {"initial": 1, "inflows": ["infection"], "outflows": ["recovery"]},
            "R": {"initial": 0, "inflows": ["recovery"], "outflows": ["lost"]},
        },
        flows={"infection": "b * S * I / N", "recovery": "g * I", "lost": "m * R"},
    )
    result = equilibria(model)
    endemic = point_at(result, S=n * g / b, I=m * n * (1 - g / b) / (g + m))
    assert endemic["stability"] == "stable"
    assert sum(endemic["values"].values()) == pytest.approx(n)
    assert len(endemic["eigenvalues"]) == 3
    assert endemic["eigenvalues"][-1] == {"real": 0, "imaginary": 0}
    assert endemic["exact"] is not None
    assert point_at(result, S=n, I=0, R=0)["stability"] == "saddle"
    assert "never changes" in result["message"]


def test_epidemic_without_loss_has_a_line_of_equilibria(make):
    model = make(
        time={"stop": 300, "step": 0.25, "method": "rk4"},
        constants={"N": 1000, "b": 0.5, "g": 0.1},
        stocks={
            "S": {"initial": "N - 1", "net_flow": "-b * S * I / N"},
            "I": {"initial": 1, "net_flow": "b * S * I / N - g * I"},
            "R": {"initial": 0, "net_flow": "g * I"},
        },
    )
    result = equilibria(model)
    assert "not isolated" in result["message"]
    assert len(result["points"]) == 2  # near the start and the end, not one per random guess
    last = min(result["points"], key=lambda p: p["values"]["S"])
    # Final size of an epidemic: ln(S0 / S) = b / g * (N - S) / N.
    s = last["values"]["S"]
    assert math.log(999 / s) == pytest.approx(5 * (1000 - s) / 1000, rel=1e-3)
    assert last["stability"] == "neutral"


def test_models_with_kinks_and_hidden_stocks(make):
    """A lookup needs finite differences; smooth adds a hidden stock that is not reported."""
    model = make(
        constants={"goal": 50},
        lookups={"response": [[-100, -20], [0, 0], [100, 20]]},
        stocks={"x": {"initial": 1, "net_flow": "response(goal - smooth(x, 3))"}},
    )
    (point,) = equilibria(model)["points"]
    assert point["values"] == {"x": pytest.approx(50)}
    assert point["stability"] == "stable"
    assert point["exact"] is None
    # Characteristic equation: s^2 + s / 3 + 0.2 / 3 = 0.
    assert point["period"] == pytest.approx(2 * math.pi / math.sqrt(0.2 / 3 - 1 / 36), rel=1e-5)


def test_multiple_root(make):
    """x' = x^2 rests only at 0, where linearisation says nothing about stability."""
    result = equilibria(make(stocks={"x": {"initial": 0.01, "net_flow": "-(x ** 2)"}}))
    (point,) = result["points"]
    assert point["values"]["x"] == pytest.approx(0, abs=1e-6)
    assert point["stability"] == "neutral"
    assert "not isolated" not in result["message"]


def test_far_away_is_not_an_equilibrium(make):
    result = equilibria(make(stocks={"x": {"initial": 1, "net_flow": "exp(-x)"}}))
    assert result["points"] == []
    assert "No equilibrium" in result["message"]


@pytest.mark.parametrize(
    ("net", "reason"),
    [
        ("time - x", "time"),
        ("step(1, 5) - x", "step"),
        ("random_normal(0, 1, 0, 1) - x", "random"),
        ("series - x", "data series"),
        ("delay_fixed(x, 2, 0) - x", "delay_fixed"),
    ],
)
def test_no_steady_meaning(make, net, reason):
    model = make(
        stocks={"x": {"initial": 1, "net_flow": net}},
        data={"series": {"times": [0, 1], "values": [1, 2]}},
    )
    with pytest.raises(ModelError, match=reason):
        equilibria(model)


def test_no_stocks_or_noise_on_a_stock(make):
    with pytest.raises(ModelError, match="no stocks"):
        equilibria(make(auxiliaries={"x": "1"}))
    with pytest.raises(ModelError, match="noise"):
        equilibria(make(stocks={"x": {"initial": 1, "net_flow": "-x", "noise": "1"}}))


# -- import --------------------------------------------------------------------------------

SIR = r"""
\begin{align*}
\frac{dS}{dt} &= -\beta S I \\
\dot{I} &= \beta SI - \gamma I \\
R' &= \gamma I
\end{align*}
S(0) = 0.99, \quad I(0) = 0.01 % comment
$\beta = 0.5$, $\gamma = 1/10$
"""


def test_import_system():
    model = import_latex(SIR, "My epidemic")
    assert model.name == "my-epidemic"
    assert {k: s.net_flow for k, s in model.stocks.items()} == {
        "S": "-(beta * S * I)",
        "I": "beta * S * I - gamma * I",
        "R": "gamma * I",
    }
    assert model.stocks["S"].initial == "0.99"
    assert {k: c.value for k, c in model.constants.items()} == {"beta": 0.5, "gamma": 0.1}
    assert "start at 0: R." in model.description
    frame = run(compile_model(model)).frame
    assert frame.sum(axis=1).to_numpy() == pytest.approx(1)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"r x (1 - x/K)", "r * x * (1 - x / K)"),
        (r"\left( a+b \right) c", "(a + b) * c"),
        (r"\frac12 x", "1 / 2 * x"),
        (r"x^{23}", "x ** 23"),
        (r"2x^2y", "2 * x ** 2 * y"),
        (r"e^{-k t}", "exp(-(k * time))"),
        (r"\sin \omega t + 1", "sin(omega * time) + 1"),
        (r"\sin^2(x)", "sin(x) ** 2"),
        (r"\max(0, |x| - \sqrt{2})", "max(0, abs(x) - sqrt(2))"),
        (r"\sqrt[3]{x}", "x ** (1 / 3)"),
        (r"\log_{10} x + \ln(x)", "log10(x) + ln(x)"),
        (r"k_1 x_{\text{in}} \cdot \beta_{2}", "k_1 * x_in * beta_2"),
        (r"\mathrm{birth\_rate} x(t)", "birth_rate * x"),
        (r"\lambda x", "lambda_ * x"),
        (r"\mathrm{sum} + \mathrm{step}", "sum_ + step_"),
        ("birthrate x", "birthrate * x"),
        ("axK", "a * x * K"),
        ("−β·x²", "-(beta * x ** 2)"),
        (
            r"\begin{cases} 1 & \text{if } t < 5 \\ x & 5 \le t < 7 \\ 0 & \text{otherwise}"
            r" \end{cases}",
            "1 if time < 5 else x if 5 <= time < 7 else 0",
        ),
    ],
)
def test_import_expressions(text, expected):
    assert import_latex(f"x' = {text}\nK = 2").stocks["x"].net_flow == expected


@pytest.mark.parametrize(
    "left",
    [
        r"\frac{dN}{dt}",
        r"\dfrac{\mathrm{d}N}{\mathrm{d}t}",
        r"\frac{d}{dt} N",
        r"\frac{dN(t)}{dt}",
        r"\frac{d N}{d t}",
        "dN/dt",
        r"\dot N",
        r"\dot{N}",
        "N'",
        "N'(t)",
    ],
)
def test_import_derivatives(left):
    assert import_latex(f"{left} = r N").stocks["N"].net_flow == "r * N"


def test_import_layouts():
    cases = r"\begin{cases} x' = y \\ y' = -x \end{cases}, \quad x(2) = 1{,}000"
    model = import_latex(cases)
    assert list(model.stocks) == ["x", "y"]
    assert model.time.start == 2
    assert float(model.stocks["x"].initial) == 1000
    model = import_latex("\\begin{aligned} x' &= a \\\\ &\\quad + b \\end{aligned}\ny = 3 x")
    assert model.stocks["x"].net_flow == "a + b"
    assert model.auxiliaries["y"].equation == "3 * x"
    assert "set to 1: a, b" in model.description
    assert model.constants["a"].value == 1


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("x' = 1\ny' = \\foo x", r"line 2: the command \\foo is not supported: y' = \\foo x"),
        (r"\ddot x = 1", "higher order"),
        (r"\frac{d^2x}{dt^2} = 1", "higher order"),
        (r"\frac{dx}{ds} = 1", "time t"),
        ("x' = (1 + 2", r"expected '\)'"),
        ("x' = 2 3", "two numbers"),
        ("x' = 1\nx' = 2", "already defined on line 1"),
        ("x' = 1, 2", "cannot read ','"),
        (r"x' = \frac{dy}{dt}", "left side"),
        ("y = 3", "no differential equation"),
        ("S(0) = 1", "no equation for its derivative"),
        ("x' = y\ny = z\nz = y", "simultaneous"),
        ("x' = 9^{9^{9^9}}", "cannot be computed"),
        ("x' = " + "(" * 5000, "nested"),
        ("x' = " + r"\sinh(" * 30 + "x" + ")" * 30, "too long"),
        ("x' = " + "+".join("x" * 3000), "too long"),
        ("x' = " + "9" * 400, "too large"),
        ("x" * 30_000, "longer than"),
        ("x' = x!", "factorial"),
        ("x' = x^23", r"write \^\{23\}"),
        ("x' = __import__('os')", "line 1"),
        ("", "no differential equation"),
    ],
)
def test_import_errors_name_the_line(text, message):
    begin = time.monotonic()
    with pytest.raises(ModelError, match=message):
        import_latex(text)
    assert time.monotonic() - begin < 2


def test_equations_can_be_imported_again(examples):
    """What the writer produces, the parser understands: the same numbers come out."""
    original = compile_model(load(examples / "predator-prey.yaml"))
    copy = import_latex(" \\\\\n".join(e["latex"] for e in equations(original)))
    copy = copy.model_copy(update={"time": original.model.time})
    before, after = run(original).frame, run(compile_model(copy)).frame
    for name in before:
        assert after[name].to_numpy() == pytest.approx(before[name].to_numpy(), rel=1e-9)


def test_states_far_from_the_run_are_found(examples):
    lake = compile_model(load(examples / "shallow-lake.yaml"))
    found = [p["values"]["phosphorus"] for p in equilibria(lake, {"loss_rate": 0.3})["points"]]
    # Sign changes of the net flow on a fine grid, without the search.
    x = np.linspace(0, 10, 1_000_001)
    net = 0.05 + x**8 / (1 + x**8) - 0.3 * x
    roots = x[:-1][np.diff(np.sign(net)) != 0]
    assert len(roots) == 3
    assert found == pytest.approx(roots, abs=1e-4)


def test_an_empty_stock_that_would_grow_is_not_stable(examples):
    model = compile_model(load(examples / "carrying-capacity.yaml"))
    changed = {"maximum_birth_fraction": 0.05}
    empty = [p for p in equilibria(model, changed)["points"] if p["values"]["population"] == 0]
    assert empty
    assert all(p["stability"] in ("unstable", "saddle") for p in empty)
