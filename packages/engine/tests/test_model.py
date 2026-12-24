"""Documents, validation messages and the safety of the equation language."""

import pytest

from stockflow.compiler import compile_model
from stockflow.errors import ExpressionError, ModelError
from stockflow.expressions import parse
from stockflow.loader import dumps, load, loads
from stockflow.simulate import run_scenarios
from stockflow.units import check_units, parse_unit

EXAMPLES = [
    "autocatalysis.yaml",
    "carrying-capacity.yaml",
    "clinic.yaml",
    "contagion-network.yaml",
    "drug-dosage.yaml",
    "epidemic.yaml",
    "falling-rock.json",
    "lake-chain.yaml",
    "outbreak-response.yaml",
    "predator-prey.yaml",
    "product-adoption.yaml",
    "regional-migration.yaml",
    "savings.toml",
    "shallow-lake.yaml",
    "share-price.yaml",
    "standards-war.yaml",
    "supply-chain.yaml",
]
REGION = {"dimensions": {"r": ["a", "b"]}, "constants": {"c": {"dims": ["r"], "value": 1}}}


def test_example_list_is_complete(examples):
    assert sorted(p.name for p in examples.iterdir() if p.suffix != ".md") == EXAMPLES


@pytest.mark.parametrize("name", EXAMPLES)
def test_examples_run_have_consistent_units_and_survive_every_format(examples, name):
    model = load(examples / name)
    assert model.name == name.split(".")[0]
    assert check_units(model) == []
    run_scenarios(compile_model(model))
    for format in ("yaml", "toml", "json"):
        assert loads(dumps(model, format), format) == model


UNSAFE = [
    "__import__('os').system('x')",
    "x.__class__",
    "(lambda: 1)()",
    "[1, 2]",
    "'text'",
    "x[0]",
    "f(*x)",
    "f(a=1)",
    "x := 3",
    "{1: 2}",
    "a if b",
    "1 ^ 2",
    "True",
    "x[1:2]",
    "(yield)",
    "x @ y",
    "x is y",
    "1) + (2; 3",
    "(" * 5000 + "1" + ")" * 5000,
]


@pytest.mark.parametrize("text", UNSAFE, ids=range(len(UNSAFE)))
def test_unsafe_or_unsupported_syntax_is_rejected(text):
    with pytest.raises(ExpressionError):
        parse(text)


@pytest.mark.parametrize(
    ("sections", "path", "message"),
    [
        ({"flows": {"f": "missing * 2"}}, "flows.f", "unknown variable 'missing'"),
        ({"flows": {"f": "open(1)"}}, "flows.f", "unknown function"),
        ({"flows": {"f": "max(1)"}}, "flows.f", "argument"),
        ({"flows": {"a": "b", "b": "a"}}, "", "simultaneous equations"),
        ({"flows": {"a": "1"}, "constants": {"a": 1}}, "flows.a", "already defined"),
        ({"constants": {"time": 1}}, "constants.time", "reserved"),
        ({"stocks": {"s": {"inflows": ["nope"]}}}, "stocks.s.inflows", "not a flow"),
        ({"stocks": {"s": {"initial": "s"}}}, "s", "at the initial time"),
        ({"scenarios": {"x": {"set": {"nope": 1}}}}, "scenarios.x", "not a constant"),
        ({"charts": [{"title": "t", "y": ["nope"]}]}, "charts.0", "unknown variable"),
        ({**REGION, "constants": {"c": {"dims": ["r"], "value": [1]}}}, "constants.c", "2 items"),
        ({**REGION, "flows": {"f": "c"}}, "flows.f", "is an array"),
        ({**REGION, "flows": {"f": "c[:]"}}, "flows.f", "only allowed inside"),
        ({**REGION, "flows": {"f": "c[z]"}}, "flows.f", "cannot index"),
        ({"flows": {"f": "smooth_n(1, 2, 3, time)"}}, "flows.f", "order"),
        ({"layout": {"ghost": [0, 0]}}, "layout.ghost", "unknown variable"),
    ],
)
def test_errors_point_to_the_problem(make, sections, path, message):
    with pytest.raises(ModelError) as caught:
        make(**sections)
    assert any(path in i.path and message in i.message for i in caught.value.issues)


def test_all_issues_are_reported_together(make):
    with pytest.raises(ModelError) as caught:
        make(flows={"a": "x1", "b": "x2", "c": "1 +"})
    assert len(caught.value.issues) == 3


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("a: 1\na: 2", "duplicate key"),
        ("a: &x [1]\nb: *x", "aliases"),
        ("- 1", "mapping"),
        ("name: x\nsurprise: 1", "Extra inputs"),
        ("name: Bad Name", "slug"),
        ("name: x\ntime: {step: 0}", "greater than 0"),
        ("name: x\ntime: {stop: 1, step: 0.3}", "multiple of step"),
        ("name: x\ntime: {stop: 1000000000, step: 0.001}", "steps"),
        ("name: x\nconstants: {c: .nan}", "finite"),
        ("!!python/object/apply:os.system ['x']", "cannot read"),
    ],
)
def test_bad_documents(source, message):
    with pytest.raises(ModelError, match=message):
        loads(source)


def test_unit_parsing():
    assert str(parse_unit("Widgets/(Week*Week)")) == "widget/week^2"
    assert parse_unit("Dmnl") == parse_unit("dimensionless")
    assert parse_unit("people/people") == parse_unit("1")
    assert parse_unit("a//b") is None
    assert parse_unit("") is None


def test_unit_mistakes_are_found():
    model = loads(
        """
name: x
time: {unit: day}
constants: {a: {value: 1, unit: kg}, b: {value: 1, unit: m}}
stocks: {s: {initial: a, inflows: [f], unit: kg}}
flows: {f: {equation: a, unit: kg}}
auxiliaries: {bad: a + b, fine: {equation: a * b, unit: m*kg}, wrong: {equation: a / b, unit: kg}}
"""
    )
    paths = [issue.path for issue in check_units(model)]
    assert paths == ["auxiliaries.bad", "auxiliaries.wrong", "stocks.s"]


def test_written_yaml_is_plain_and_paths_hide_validators():
    text = dumps(loads("name: x\nconstants: {a: 50, b: 0.5, c: 1.0e-7}"))
    assert "a: 50\n" in text
    assert "!!" not in text
    with pytest.raises(ModelError) as caught:
        loads("name: x\noptimization: {o: {goal: fit, variable: a, parameters: {a: [2, 1]}}}")
    assert [i.path for i in caught.value.issues] == ["optimization.o"]
