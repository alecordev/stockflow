"""Lookup tables: the single-run and the batch version must agree everywhere."""

import math

import numpy as np
import pytest

from stockflow.runtime import make_table

X, Y = [0.0, 1.0, 3.0], [0.0, 2.0, 4.0]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("linear", {-1: 0, 0.5: 1, 1: 2, 2: 3, 3: 4, 9: 4}),
        ("hold", {-1: 0, 0.5: 0, 1: 2, 2: 2, 3: 4, 9: 4}),
        ("extrapolate", {-1: -2, 0.5: 1, 1: 2, 2: 3, 3: 4, 5: 6}),
    ],
)
def test_modes(mode, expected):
    points = list(expected)
    scalar, vector = make_table(X, Y, mode, False), make_table(X, Y, mode, True)
    assert [scalar(float(v)) for v in points] == pytest.approx(list(expected.values()))
    assert vector(np.array(points, dtype=float)) == pytest.approx(list(expected.values()))


@pytest.mark.parametrize("mode", ["linear", "hold", "extrapolate"])
def test_one_point_and_missing_input(mode):
    for value in (-5.0, 2.0, 5.0):
        assert make_table([2.0], [7.0], mode, False)(value) == 7
        assert make_table([2.0], [7.0], mode, True)(np.array([value]))[0] == 7
    assert math.isnan(make_table(X, Y, mode, False)(math.nan))
