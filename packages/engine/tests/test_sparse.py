"""The sparse Jacobian of the implicit method: structure, factors and results."""

import math

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from stockflow import kernels, simulate
from stockflow.simulate import run, run_batch
from stockflow.sparse import colour, dependencies, make_pattern, no_pattern

SDIRK = {"start": 0, "stop": 2, "step": 0.5, "method": "stiff"}


def chain(size, reaction="0", ends=("0", "0"), rate=1.0):
    """Diffusion between neighbours, as equations of single stocks."""
    stocks = {}
    for i in range(size):
        left = f"x{i - 1}" if i else ends[0]
        right = f"x{i + 1}" if i < size - 1 else ends[1]
        flow = f"{rate!r} * ({left} - 2 * x{i} + {right}) + ({reaction.replace('x', f'x{i}')})"
        start = math.sin(math.pi * (i + 1) / (size + 1))
        stocks[f"x{i}"] = {"initial": start, "net_flow": flow}
    return stocks


def grid(side):
    """Neighbours on a square: elimination in the wrong order would fill the matrix."""
    rows = []
    for i in range(side * side):
        a, b = divmod(i, side)
        near = [(a, b), (a - 1, b), (a + 1, b), (a, b - 1), (a, b + 1)]
        rows.append(sorted(p * side + q for p, q in near if 0 <= p < side and 0 <= q < side))
    return rows


def arrow(size):
    return [list(range(size)), *([0, i] for i in range(1, size))]


def random_rows(size, seed):
    chosen = np.random.default_rng(seed).random((size, size)) < 2 / size
    return [np.flatnonzero(row).tolist() for row in chosen]


def test_dependencies_follow_flows_auxiliaries_and_hidden_stocks(make):
    model = make(
        constants={"k": 1},
        stocks={
            "a": {"inflows": ["f"]},
            "b": {"outflows": ["f"], "inflows": ["g"]},
            "c": {"net_flow": "smooth(b, 2) + delay_fixed(a, 1, 0)"},
            "d": {"net_flow": "time"},
        },
        flows={"f": "k * mid", "g": "random_uniform(0, 1) * d"},
        auxiliaries={"mid": "b + 1"},
    )
    stocks = model.ids("stock")
    found = {
        name: {stocks[j] for j in row}
        for name, row in zip(stocks, dependencies(model), strict=True)
    }
    hidden = next(name for name in stocks if name.startswith("#"))
    # What a fixed delay holds is constant within a step.
    assert found == {
        "a": {"b"}, "b": {"b", "d"}, "c": {hidden}, "d": set(), hidden: {hidden, "b"}
    }  # fmt: skip


@pytest.mark.parametrize("rows", [grid(6), arrow(30), random_rows(60, 1), [[]], [[0]], []])
def test_columns_of_a_colour_share_no_row(rows):
    groups = colour(rows)
    assert sorted(j for group in groups for j in group) == list(range(len(rows)))
    for group in groups:
        for row in rows:
            assert len(set(group) & set(row)) <= 1


def test_few_colours_are_enough():
    assert len(colour([[j for j in (i - 1, i, i + 1) if 0 <= j < 500] for i in range(500)])) == 3
    assert len(colour(grid(20))) <= 9
    assert len(colour(arrow(50))) == 50


@pytest.mark.parametrize("rows", [grid(7), arrow(40), random_rows(80, 2), random_rows(50, 3)])
def test_factors_solve_the_system(rows):
    size = len(rows)
    pattern = make_pattern(rows, dense=False)
    column_ends, entry_rows, targets, order, pointers, columns, diagonal = pattern[2:]
    rng = np.random.default_rng(4)
    values = rng.normal(size=len(entry_rows))
    full = np.zeros((size, size))
    for j in range(size):
        for e in range(column_ends[j], column_ends[j + 1]):
            full[entry_rows[e], j] = values[e]
    scale = 0.05
    m = np.zeros(len(columns))
    m[targets] = -scale * values
    m[diagonal] += 1
    factors = (m, order, pointers, columns, diagonal)
    kernels._factorize_sparse.py_func(*factors, np.zeros(size))
    b = rng.normal(size=size)
    expected = np.linalg.solve(np.eye(size) - scale * full, b)
    kernels._solve_sparse.py_func(*factors, b, np.zeros(size))
    np.testing.assert_allclose(b, expected, rtol=1e-10, atol=1e-12)


def test_a_vanishing_pivot_is_noticed(monkeypatch):
    # 1 - 1 * 1 = 0 in the first place: only an exchange of rows would help.
    monkeypatch.setattr(kernels, "_solve_sparse", kernels._solve_sparse.py_func)
    monkeypatch.setattr(kernels, "_copy", kernels._copy.py_func)
    column_ends, entry_rows, targets, *factors = make_pattern([[0, 1], [0, 1]], dense=False)[2:]
    first = factors[0][0]
    for corner, fine in ((1.0, False), (0.5, True)):
        full = np.array([[2.0, 3.0], [3.0, 2.0]])
        full[first, first] = corner
        jacobian = full.T.ravel()  # by column
        m = np.zeros(4)
        m[targets] = -jacobian
        m[factors[3]] += 1
        kernels._factorize_sparse.py_func(m, *factors, np.zeros(2))
        accurate = kernels._accurate.py_func(1.0, jacobian, column_ends, entry_rows, m, *factors)
        assert bool(accurate) is fine


def test_order_avoids_new_entries():
    # In the given order an arrow would become a full matrix.
    assert len(make_pattern(arrow(100))[7]) == 3 * 100 - 2
    assert len(make_pattern(grid(30))[7]) < 30_000  # of 810,000


def test_full_matrices_where_they_are_better():
    everyone = [list(range(60))] * 60
    assert len(make_pattern(everyone)[5]) == 0
    assert len(make_pattern(grid(4))[5]) == 0  # small
    assert len(make_pattern(grid(10))[5]) == 100
    assert len(make_pattern(grid(10), dense=True)[5]) == 0
    assert [len(part) for part in no_pattern()] == [0] * 9


@pytest.mark.parametrize("dense", [False, True])
def test_diffusion_decays_as_its_closed_form(make, monkeypatch, dense):
    monkeypatch.setattr(simulate, "_compile_pays", lambda *_: True)
    size, rate = 60, 2000.0
    model = make(time=SDIRK, stocks=chain(size, rate=rate))
    model._pattern = make_pattern(dependencies(model), dense=dense)
    frame = run(model).frame
    # The first sine is an eigenvector of the matrix of second differences.
    decay = 2 * rate * (1 - math.cos(math.pi / (size + 1)))
    expected = np.exp(-decay * frame.index.to_numpy())
    x = frame["x20"].to_numpy()
    assert x / x[0] == pytest.approx(expected, abs=2e-6)


def test_sparse_full_and_scipy_agree(make, monkeypatch):
    monkeypatch.setattr(simulate, "_compile_pays", lambda *_: True)
    size = 100
    stocks = chain(size, "30 * x * (1 - x) - 100 * x ** 3", ("1", "0"), 500.0)
    model = make(time=SDIRK, stocks=stocks)
    assert len(model.pattern[5]) == size
    sparse = run(model).frame.to_numpy()
    model._pattern = make_pattern(dependencies(model), dense=True)
    np.testing.assert_allclose(run(model).frame.to_numpy(), sparse, rtol=1e-9, atol=1e-11)

    def rates(_, x):
        near = np.concatenate([[1], x, [0]])
        return 500 * (near[:-2] - 2 * x + near[2:]) + 30 * x * (1 - x) - 100 * x**3

    exact = solve_ivp(rates, (0, 2), sparse[0], "Radau", rtol=1e-9, atol=1e-11).y[:, -1]
    np.testing.assert_allclose(sparse[-1], exact, atol=3e-6)


def test_batches_use_the_pattern(make):
    model = make(time=SDIRK, constants={"k": 1}, stocks=chain(40, "0 - k * x", rate=100.0))
    k = np.array([0.0, 1, 3])
    _, table = run_batch(model, {"k": k}, ["x10"])
    decay = 200 * (1 - math.cos(math.pi / 41)) + k
    assert table[-1, 0] / table[0, 0] == pytest.approx(np.exp(-2 * decay), abs=1e-6)
