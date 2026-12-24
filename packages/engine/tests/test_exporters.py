"""Exported Python and JavaScript programs are run and compared with the engine; others are read."""

import ast
import json
import math
import runpy
import shutil
import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from stockflow.compiler import compile_model
from stockflow.dates import labels
from stockflow.errors import ModelError, SimulationError
from stockflow.exporters import (
    TARGETS,
    export_model,
    latex_text,
    one_line,
    script_literal,
)
from stockflow.loader import load
from stockflow.simulate import run

# JavaScript has tests of its own, because its programs carry texts as data.
PROGRAMS = [t for t in TARGETS if t not in ("latex", "javascript")]
EVIL = 'x"\'); import os\n%{ %} #= =# \u2028\u202e \\end{document} $ & """ */ \r?`'


def compare(compiled, folder, tolerance):
    path = folder / "model.py"
    path.write_text(export_model(compiled, "python"), encoding="utf-8")
    results, frame = runpy.run_path(str(path))["results"], run(compiled).frame
    assert list(results) == ["time", *frame.columns]
    np.testing.assert_allclose(results["time"], frame.index.to_numpy(), rtol=1e-12)
    for name in frame:
        expected = frame[name].to_numpy()
        size = max(1e-9, float(np.abs(expected).max()))
        np.testing.assert_allclose(
            results[name], expected, rtol=0, atol=tolerance * size, err_msg=name
        )


def test_python_reproduces_examples(examples, tmp_path):
    """All examples except those with agents and processes, which are refused by name."""
    compared = 0
    for path in [p for p in sorted(examples.iterdir()) if p.suffix != ".md"]:
        compiled = compile_model(load(path))
        if compiled.model.agents or compiled.model.processes:
            with pytest.raises(ModelError, match="no equivalent"):
                export_model(compiled, "python")
            continue
        # Programs with fixed steps repeat the engine; solvers agree within their errors.
        exact = "solve_ivp" not in export_model(compiled, "python")
        compare(compiled, tmp_path, 1e-9 if exact else 1e-4)
        compared += 1
    assert compared >= 10


@pytest.mark.parametrize("method", ["euler", "heun", "rk4", "rk45", "stiff"])
def test_python_methods(method, examples, tmp_path):
    model = load(examples / "carrying-capacity.yaml")
    model.time.method = method
    compare(compile_model(model), tmp_path, 1e-4 if method in ("rk45", "stiff") else 1e-9)


@pytest.fixture
def features(make):
    """Everything the language offers, with names that collide in the targets."""
    return make(
        title=EVIL,
        description=EVIL,
        time={
            "start": 2,
            "stop": 12,
            "step": 0.25,
            "save_step": 0.5,
            "method": "rk4",
            "unit": EVIL,
        },
        dimensions={"region": ["north", "south"]},
        constants={
            "a": {"value": 2, "unit": EVIL, "doc": EVIL},
            "T": 3,
            "np": 1,
            "end": 1.5,
            "function": 4,
            "model": 5,
            "_u": 1,
            "w": {"dims": ["region"], "value": [1, 2]},
        },
        data={"obs": {"times": [0, 5, 9], "values": [1, 4, 2], "mode": "hold"}},
        lookups={
            "f": {"points": [[0, 0], [1, 2], [1, 3], [2, 1]], "mode": "extrapolate", "doc": EVIL},
            "one": [[0, 3]],
        },
        stocks={
            "x": {
                "initial": "a * 10 + rate",
                "inflows": ["rate"],
                "outflows": ["out"],
                "non_negative": True,
            },
            "y": {"initial": 1, "net_flow": "-y / T + np - end", "noise": "0.1 * y"},
            "s": {"initial": 5, "net_flow": "-(s - smooth3(x, T))"},
            "p": {"dims": ["region"], "initial": "w[region]", "net_flow": "w[region] - p[region]"},
        },
        flows={
            "rate": "delay_fixed(aux, 1.5, 7) + pulse(4, 1) - 2 ** -a ** 0.5",
            "out": "max(3, x / 2, 1) if x > 1 and not (y > 5 or x) else x * 0.7",
        },
        auxiliaries={
            "aux": "f(y) + one(3) + obs + step(3, 5) * 2 + ramp(1, 3, 6) + pulse_train(3, 1, 2, 9)",
            "held": "sample_if_true(pulse(6, .5), x, 9)",
            "m": "mod(-x, 3) + (-x) % 3 + quantum(x, .4) + integer(-x) + floor(-x)",
            "z": "random_uniform(0, 1) + random_normal(-1, 1, 0, .5) + random_exponential(2)",
            "safe": "zidz(1, y - y) + xidz(1, 0, time) + (x > 1) * (y <= 1) * 2",
            "minus": "3 - (2 - x) - -x - (a - np - end) + a / (T / 2) / 2",
            "ini": "initial(x) + trend(x, 2, .1) + forecast(x, 3, 1) + active_initial(x, 4)",
            "clock": "time_step * initial_time + final_time + pi",
            "all": "sum(p[:]) + prod(p[:]) + vmax(p[:])",
        },
    )


def test_python_reproduces_every_function(features, tmp_path):
    """Including random numbers, delays, samples, pulses under Runge-Kutta and saved steps."""
    compare(features, tmp_path, 1e-9)


def test_python_without_stocks(make, tmp_path):
    compare(make(auxiliaries={"x": "time * 2"}), tmp_path, 1e-12)


@pytest.mark.parametrize("target", PROGRAMS)
def test_text_stays_in_comments(target, features):
    program = export_model(features, target)
    mark = "%" if target == "matlab" else "#"
    assert "import os" in program
    for line in program.split("\n"):
        assert line.isprintable()
        if "import os" in line:
            assert mark in line[: line.index('x"')]
            assert not line.lstrip().startswith(("%{", "#="))


def test_title_cannot_change_the_encoding(make):
    program = export_model(make(title="coding: utf-7", description="coding: utf-7"), "python")
    assert "utf-7" not in "\n".join(program.split("\n")[:2])
    ast.parse(program.encode())


@pytest.mark.parametrize("target", PROGRAMS)
def test_names_and_parameters(target, features, examples):
    program = export_model(compile_model(load(examples / "predator-prey.yaml")), target)
    assign = "<-" if target == "r" else "="
    assert f"predation_rate {assign} 0.035" in program
    assert program.index(f"predation_rate {assign}") < program.index("predators * prey")
    # "function" is a reserved word everywhere but in Python.
    renamed = f"function_ {assign} 4" in export_model(features, target)
    assert renamed == (target != "python")


def test_brackets_balance(features):
    for target in PROGRAMS:
        mark = "%" if target == "matlab" else "#"
        lines = [
            line.split(f"  {mark} ")[0]
            for line in export_model(features, target).split("\n")
            if not line.lstrip().startswith(mark)
        ]
        code = "\n".join(lines)
        for left, right in ("()", "[]", "{}"):
            assert code.count(left) == code.count(right), (target, left)


def test_groups_have_no_equivalent(make):
    model = make(agents={"person": {"count": 10}}, auxiliaries={"x": "person.count"})
    for target in PROGRAMS:
        with pytest.raises(ModelError, match="person"):
            export_model(model, target)
    assert "simulated individually" in export_model(model, "latex")
    with pytest.raises(ModelError, match="unknown target"):
        export_model(model, "cobol")


def test_latex_document(features, examples):
    for compiled in (features, compile_model(load(examples / "supply-chain.yaml"))):
        text = export_model(compiled, "latex")
        assert text.startswith(r"\documentclass{article}")
        assert text.count(r"\end{document}") == 1
        assert text.count(r"\begin{align*}") == text.count(r"\end{align*}")
        assert text.isascii()


def test_free_text():
    assert one_line("a\n b\u2028c\x00\u202ed") == "a b cd"
    assert latex_text("50% of $x_1$ & α\\") == (
        r"50\% of \$x\_1\$ \& \ensuremath{\alpha}\textbackslash{}"
    )
    assert latex_text("población") == "población"
    assert latex_text("漢") == "[U+6F22]"


# -- JavaScript ----------------------------------------------------------------------------

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="Node is not installed")
METHODS = ["euler", "heun", "rk4", "rk45", "stiff"]


def node(folder, compiled, calls):
    """Results of ``simulate`` for each pair of overrides and options; an error becomes its text."""
    (folder / "model.js").write_text(export_model(compiled, "javascript"), encoding="utf-8")
    (folder / "calls.json").write_text(json.dumps(calls), encoding="utf-8")
    (folder / "main.js").write_text(
        """const { readFileSync } = require("node:fs");
const model = require("./model.js");
const calls = JSON.parse(readFileSync(__dirname + "/calls.json", "utf8"));
const found = calls.map(([overrides, options]) => {
  try {
    return model.simulate(overrides, options);
  } catch (error) {
    return error.message;
  }
});
console.log(JSON.stringify({ found, model }));
""",
        encoding="utf-8",
    )
    command = [str(NODE), str(folder / "main.js")]
    done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=100, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def close(found, frame, tolerance):
    assert list(found["series"]) == list(frame.columns)
    np.testing.assert_allclose(found["time"], frame.index.to_numpy(), rtol=1e-14)
    for name in frame:
        expected = frame[name].to_numpy()
        size = max(1e-9, float(np.abs(expected).max()))
        np.testing.assert_allclose(
            found["series"][name], expected, rtol=0, atol=tolerance * size, err_msg=name
        )


@needs_node
def test_javascript_reproduces_examples_with_every_method(examples, tmp_path):
    compared = solved = 0
    for path in [p for p in sorted(examples.iterdir()) if p.suffix != ".md"]:
        compiled = compile_model(load(path))
        if compiled.model.agents or compiled.model.processes:
            with pytest.raises(ModelError, match="no equivalent in javascript"):
                export_model(compiled, "javascript")
            continue
        if compiled.ids("noise"):
            continue  # other draws: see the tests of the distributions
        scenarios = [s.set for s in compiled.model.scenarios.values()]
        calls = [({}, {"method": m}) for m in METHODS] + [(s, {}) for s in scenarios]
        results = node(tmp_path, compiled, calls)["found"]
        for (overrides, options), found in zip(calls, results, strict=True):
            time = compiled.model.time.model_copy(update=options)
            if isinstance(found, str):  # the steps are too long for a stiff example
                with pytest.raises(SimulationError) as caught:
                    run(compiled, overrides, time=time)
                assert found == str(caught.value)
                continue
            frame = run(compiled, overrides, time=time).frame
            solved += 1
            if time.method == "rk45" and path.stem == "autocatalysis":
                tolerance = 1e-3  # stiff: the steps, at the edge of stability, amplify rounding
            else:
                tolerance = 1e-12 if time.method in METHODS[:3] else 1e-6
            close(found, frame, tolerance)
        compared += 1
    assert compared >= 9
    assert solved >= 5 * compared


@needs_node
def test_javascript_functions(make, tmp_path):
    """The cases with which the machine code is compared with Python."""
    cases = runpy.run_path(str(Path(__file__).with_name("test_native.py")))["CASES"]
    points = [[-4, 1], [-1, 5], [-1, 6], [2, 0], [4, 3]]
    compiled = make(
        time={"start": 0, "stop": 12, "step": 0.125, "method": "rk4"},
        dimensions={"r": [f"e{i}" for i in range(9)]},
        constants={"k": {"dims": ["r"], "value": [0.5 + i / 9 for i in range(9)]}},
        lookups={
            **{f"f_{m}": {"points": points, "mode": m} for m in ("linear", "hold", "extrapolate")},
            "f_single": [[0, 4]],
        },
        stocks={"x": {"initial": -6, "net_flow": "1"}},
        auxiliaries={f"y_{name}": text for name, text in cases.items()},
    )
    close(node(tmp_path, compiled, [({}, {})])["found"][0], run(compiled).frame, 1e-12)


@needs_node
def test_javascript_memory_rules_and_limits(make, tmp_path):
    compiled = make(
        time={"start": 1, "stop": 21, "step": 0.25, "save_step": 0.5},
        constants={"wait": 1.5, "speed": 1, "level": 6},
        data={"d": {"times": [1, 8, 21], "values": [1, 5, 2]}},
        rules={"slow": {"when": "x > level", "until": "x < 3", "at_least": 2, "set": {"speed": 3}}},
        stocks={
            "x": {"initial": 5, "inflows": ["up"], "outflows": ["down"], "non_negative": True},
        },
        flows={"up": "d", "down": "speed * delay_fixed(up, wait, 2)"},
        auxiliaries={
            "a": "sample_if_true(mod(time, 3) < 1, x, 7) + smooth3(x, 2) + trend(x, 3, 0)",
            "b": "initial(x) + delay1(d, 2) + latch(x > 6, x < 4, 1) + forecast(x, 3, 1)",
        },
    )
    calls = [({}, {"method": m}) for m in METHODS]
    calls += [({"wait": w}, {}) for w in (0, 0.625, 0.875, 100)]  # halves of a step as well
    calls += [({"speed": 2}, {"stop": 11, "save_step": 1, "start": 0, "step": 0.5})]
    results = node(tmp_path, compiled, calls)["found"]
    for (overrides, options), found in zip(calls, results, strict=True):
        time = compiled.model.time.model_copy(update=options)
        close(found, run(compiled, overrides, time=time).frame, 1e-9)


@needs_node
def test_javascript_stiff_reference_problem(make, tmp_path):
    robertson = make(
        time={"stop": 1000, "step": 10, "method": "stiff"},
        stocks={
            "a": {"initial": 1, "net_flow": "-0.04 * a + 1e4 * b * c"},
            "b": {"initial": 0, "net_flow": "0.04 * a - 1e4 * b * c - 3e7 * b ** 2"},
            "c": {"initial": 0, "net_flow": "3e7 * b ** 2"},
        },
    )
    [found, message] = node(tmp_path, robertson, [({}, {}), ({}, {"method": "euler"})])["found"]
    final = [values[-1] for values in found["series"].values()]
    # SciPy, Radau, relative tolerance 1e-10
    assert final == pytest.approx([0.336874531, 2.01370232e-6, 0.663123456], rel=1e-6)
    assert message == "cannot compute 'b' at time 60: the value grew too large"


@needs_node
def test_javascript_random_numbers_follow_their_laws(make, tmp_path):
    steps = 40_000
    compiled = make(
        time={"stop": steps, "step": 1},
        stocks={"w": {"initial": 0, "net_flow": "0", "noise": "2"}},
        auxiliaries={
            "u": "random_uniform(0, 1)",
            "z": "random_normal(-9, 9, 0, 1)",
            "e": "random_exponential(3)",
        },
    )
    calls = [({}, {}), ({}, {}), ({}, {"seed": 2})]
    first, again, other = (r["series"] for r in node(tmp_path, compiled, calls)["found"])
    assert first == again
    assert first["u"] != other["u"]
    u, z, e, w = (np.array(first[k]) for k in ("u", "z", "e", "w"))
    error = 4 / math.sqrt(steps)
    assert u.min() >= 0
    assert u.max() < 1
    assert u.mean() == pytest.approx(0.5, abs=error * math.sqrt(1 / 12))
    assert u.var() == pytest.approx(1 / 12, rel=0.03)
    assert z.mean() == pytest.approx(0, abs=error)
    assert z.std() == pytest.approx(1, rel=0.02)
    assert (z**4).mean() == pytest.approx(3, rel=0.1)
    assert e.mean() == pytest.approx(3, abs=3 * error)
    assert np.diff(w).std() == pytest.approx(2, rel=0.02)
    rows = [u, z, e, np.append(np.diff(w), 0), np.append(u[1:], 0), np.append(z[1:], 0)]
    assert np.abs(np.corrcoef(rows) - np.eye(6)).max() < error


@needs_node
def test_javascript_geometric_brownian_motion(make, tmp_path):
    compiled = make(
        time={"stop": 1, "step": 0.02, "save_step": 1},
        stocks={"x": {"initial": 1, "net_flow": "0.1 * x", "noise": "0.4 * x"}},
    )
    results = node(tmp_path, compiled, [({}, {"seed": i}) for i in range(4000)])["found"]
    logs = np.log([r["series"]["x"][-1] for r in results])
    assert logs.mean() == pytest.approx(0.1 - 0.4**2 / 2, abs=4 * 0.4 / math.sqrt(4000))
    assert logs.std() == pytest.approx(0.4, rel=0.05)


ERRORS = [
    "1 / (time - 5)",
    "ln(5 - time)",
    "sqrt(5 - time)",
    "(5 - time) ** 0.5",
    "(time - 5) ** -1",
    "arcsin(time / 5)",
    "exp(time * 100)",
    "10 ** (time * 50)",
    "mod(1, 5 - time)",
    "k / (k - 1)",
    "delay_fixed(1, -k, 0)",
]


@needs_node
@pytest.mark.parametrize("equation", ERRORS)
def test_javascript_errors_are_those_of_the_engine(make, tmp_path, equation):
    compiled = make(
        time={"stop": 10}, constants={"k": 1}, auxiliaries={"x": equation, "y": "min(x, 1)"}
    )
    with pytest.raises(SimulationError) as caught:
        run(compiled)
    [found] = node(tmp_path, compiled, [({}, {})])["found"]
    assert found == str(caught.value)


@needs_node
@pytest.mark.parametrize("method", METHODS)
def test_javascript_errors_inside_a_step(make, tmp_path, method):
    compiled = make(
        time={"stop": 10, "method": method},
        dimensions={"r": ["n"]},
        stocks={"x": {"dims": ["r"], "initial": 4, "net_flow": "-0.9 - 0 * ln(x[r])"}},
    )
    with pytest.raises(SimulationError) as caught:
        run(compiled)
    [found] = node(tmp_path, compiled, [({}, {})])["found"]
    assert found == str(caught.value)


@needs_node
def test_javascript_refuses_wrong_arguments(make, tmp_path):
    compiled = make(constants={"k": 1}, auxiliaries={"x": "k"})
    cases = [
        ({"q": 1}, {}, "'q' is not a constant"),
        ({"k": None}, {}, "finite"),
        ({}, {"stop": -1}, "stop after start"),
        ({}, {"step": 0.3}, "multiple of step"),
        ({}, {"save_step": 1.5}, "multiple of step"),
        ({}, {"method": "constructor"}, "method"),
        ({}, {"speed": 1}, "unknown option"),
        ({}, {"seed": 0.5}, "seed"),
        ({}, {"step": 1e-9}, "steps"),
    ]
    results = node(tmp_path, compiled, [(a, b) for a, b, _ in cases])["found"]
    for (_, _, expected), found in zip(cases, results, strict=True):
        assert expected in found


@needs_node
@pytest.mark.parametrize(
    ("unit", "origin", "span"),
    [
        ("day", "2020-02-27", (0, 5, 0.25)),
        ("month", "2023-10-31", (-3, 6, 0.5)),
        ("years", "2020-02-29T06:30", (0, 4, 0.3)),
        ("quarter", "0050-01-31", (0, 3, 1)),
        ("second", "2024-12-31T23:59:58", (0, 4, 0.5)),
        ("year", "9990-01-01", (0, 30, 1)),
    ],
)
def test_javascript_dates(make, tmp_path, unit, origin, span):
    start, stop, step = span
    stop = start + round((stop - start) / step) * step
    compiled = make(
        time={"start": start, "stop": stop, "step": step, "unit": unit, "origin": origin},
        auxiliaries={"x": "time"},
    )
    [found] = node(tmp_path, compiled, [({}, {})])["found"]
    assert found["dates"] == labels(found["time"], origin, unit)
    assert found["dates"] is None or date.fromisoformat(found["dates"][0][:10])


def test_javascript_every_function_and_hostile_text(features, tmp_path):
    program = export_model(features, "javascript")
    for mark in ("</", "<!--", "\u2028", "\u202e"):
        assert mark not in program
    if NODE is None:
        return
    answer = node(tmp_path, features, [({}, {})])
    assert answer["model"]["title"] == EVIL
    assert answer["model"]["time"]["unit"] == EVIL
    found, frame = answer["found"][0], run(features).frame
    # Noise reaches everything but these.
    steady = ["obs", "clock", "p[north]", "p[south]", "all"]
    for name in steady:
        assert found["series"][name] == pytest.approx(frame[name].to_numpy(), rel=1e-12), name
    assert list(found["series"]) == list(frame.columns)


def test_javascript_text_cannot_leave_its_place(make, tmp_path):
    evil = "</script><!-- <script>alert(1)//*/`${1}'\"\\\u2028\n; throw 1"
    compiled = make(
        title=evil,
        description=evil,
        constants={"__proto__": {"value": 2, "doc": evil, "label": evil, "range": [0, 5]}},
        scenarios={evil: {"title": evil, "set": {"__proto__": 3}}},
        lookups={"f": {"points": [[0, 1], [1, 2]], "doc": evil}},
        auxiliaries={"constructor": {"equation": "f(__proto__)", "unit": evil, "doc": evil}},
        charts=[{"title": evil, "y": ["constructor"]}],
    )
    program = export_model(compiled, "javascript")
    lowered = program.lower()
    assert "</" not in program
    assert "<!--" not in program
    assert "<script" not in lowered
    assert all(line.isprintable() for line in program.split("\n"))
    if NODE is None:
        return
    calls = [({}, {})]
    answer = node(tmp_path, compiled, calls)
    assert answer["model"]["description"] == evil
    assert answer["model"]["constants"][0]["id"] == "__proto__"
    assert answer["model"]["scenarios"][0]["set"] == {"__proto__": 3}
    assert answer["found"][0]["series"]["constructor"][-1] == 2


def test_javascript_metadata(examples):
    compiled = compile_model(load(examples / "regional-migration.yaml"))
    program = export_model(compiled, "javascript")
    assert program.startswith("//")
    assert "const stockflow = (() => {" in program
    assert '"range": [0.0, 0.2, 0.005]' in program
    assert '"y": ["population[coast]", "population[valley]", "population[highlands]"]' in program


def test_script_literal():
    text = script_literal({"__proto__": ["<b>", "\u2028", None, True, 1.5], "a": {}})
    assert text == '{["__proto__"]: ["\\u003cb\\u003e", "\\u2028", null, true, 1.5], "a": {}}'
