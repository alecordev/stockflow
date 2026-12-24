"""Functions available to generated code, in scalar and vector (many runs) versions."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable, Sequence
from functools import reduce
from typing import Any

import numpy as np

Table = Callable[[Any], Any]


def _pulse(th: float, dt: float, start: float, width: float) -> float:
    return 1.0 if start < th < start + max(width, dt) else 0.0


def _pulse_train(
    th: float, dt: float, start: float, width: float, period: float, end: float
) -> float:
    if not start < th < end:
        return 0.0
    if period <= 0:
        return 1.0
    return 1.0 if (th - start) % period < max(width, dt) else 0.0


def _ramp(t: float, slope: float, start: float, end: float) -> float:
    return slope * max(0.0, min(t, end) - start)


def _quantum(x: float, unit: float) -> float:
    return unit * math.trunc(x / unit) if unit > 0 else x


SCALAR: dict[str, Any] = {
    "sum_": lambda *a: sum(a),
    "prod_": lambda *a: math.prod(a),
    "abs_": abs,
    "sqrt_": math.sqrt,
    "exp_": math.exp,
    "ln_": math.log,
    "log10_": math.log10,
    "sin_": math.sin,
    "cos_": math.cos,
    "tan_": math.tan,
    "arcsin_": math.asin,
    "arccos_": math.acos,
    "arctan_": math.atan,
    "floor_": lambda x: float(math.floor(x)),
    "integer_": lambda x: float(math.trunc(x)),
    "min_": min,
    "max_": max,
    "mod_": lambda a, b: a % b,
    "pow_": math.pow,
    "quantum_": _quantum,
    "zidz_": lambda a, b: a / b if abs(b) > 1e-6 else 0.0,
    "xidz_": lambda a, b, x: a / b if abs(b) > 1e-6 else x,
    "pulse_": _pulse,
    "pulse_train_": _pulse_train,
    "ramp_": _ramp,
}


def _v_xidz(a: Any, b: Any, x: Any) -> Any:
    zero = np.abs(b) <= 1e-6
    return np.where(zero, x, a / np.where(zero, 1.0, b))


def _v_pulse_train(th: Any, dt: Any, start: Any, width: Any, period: Any, end: Any) -> Any:
    inside = (th > start) & (th < end)
    safe = np.where(np.asarray(period) > 0, period, 1.0)
    on = np.where(np.asarray(period) > 0, (th - start) % safe < np.maximum(width, dt), True)
    return (inside & on) * 1.0


def _v_quantum(x: Any, unit: Any) -> Any:
    safe = np.where(np.asarray(unit) > 0, unit, 1.0)
    return np.where(np.asarray(unit) > 0, safe * np.trunc(x / safe), x)


VECTOR: dict[str, Any] = {
    "sum_": lambda *a: reduce(np.add, a),
    "prod_": lambda *a: reduce(np.multiply, a),
    "abs_": np.abs,
    "sqrt_": np.sqrt,
    "exp_": np.exp,
    "ln_": np.log,
    "log10_": np.log10,
    "sin_": np.sin,
    "cos_": np.cos,
    "tan_": np.tan,
    "arcsin_": np.arcsin,
    "arccos_": np.arccos,
    "arctan_": np.arctan,
    "floor_": np.floor,
    "integer_": np.trunc,
    "min_": lambda *a: reduce(np.minimum, a),
    "max_": lambda *a: reduce(np.maximum, a),
    "mod_": np.mod,
    "pow_": np.power,
    "quantum_": _v_quantum,
    "zidz_": lambda a, b: _v_xidz(a, b, 0.0),
    "xidz_": _v_xidz,
    "pulse_": lambda th, dt, s, w: ((th > s) & (th < s + np.maximum(w, dt))) * 1.0,
    "pulse_train_": _v_pulse_train,
    "ramp_": lambda t, k, s, e: k * np.maximum(0.0, np.minimum(t, e) - s),
    "where": np.where,
    "not_": lambda a: np.logical_not(a) * 1.0,
    "and_": lambda *a: reduce(np.logical_and, a) * 1.0,
    "or_": lambda *a: reduce(np.logical_or, a) * 1.0,
}


def make_table(xs: Sequence[float], ys: Sequence[float], mode: str, vector: bool) -> Table:
    """Interpolating function over points sorted by x. Outside the range it holds the ends,
    unless ``mode`` is ``extrapolate``."""
    x, y = [float(v) for v in xs], [float(v) for v in ys]
    last = len(x) - 1
    if vector:
        ax, ay = np.array(x), np.array(y)
        if mode == "hold":
            return lambda v: ay[np.clip(np.searchsorted(ax, v, side="right") - 1, 0, last)]
        if mode == "linear" or last == 0:
            return lambda v: np.interp(v, ax, ay)
        left = (y[1] - y[0]) / (x[1] - x[0]) if x[1] > x[0] else 0.0
        right = (y[-1] - y[-2]) / (x[-1] - x[-2]) if x[-1] > x[-2] else 0.0

        def extrapolated(v: Any) -> Any:
            inner = np.interp(v, ax, ay)
            return inner + left * np.minimum(v - ax[0], 0) + right * np.maximum(v - ax[-1], 0)

        return extrapolated

    if last == 0:
        return lambda v: y[0]

    def scalar(v: float) -> float:
        if v != v:  # NaN
            return v
        i = bisect_right(x, v) - 1
        if mode == "hold":
            return y[min(max(i, 0), last)]
        if mode != "extrapolate":
            if i < 0:
                return y[0]
            if i >= last:
                return y[last]
        i = min(max(i, 0), last - 1)
        width = x[i + 1] - x[i]
        return y[i] + (y[i + 1] - y[i]) * (v - x[i]) / width if width else y[i]

    return scalar
