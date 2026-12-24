"""Time stepping: Euler, Heun, classic Runge-Kutta, adaptive Dormand-Prince, and an implicit method.

Discontinuous inputs, noise and discrete memory are constant within a step, so every method can
run every model. The adaptive methods take as many inner steps as accuracy requires.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from .errors import SimulationError
from .schema import Method

State = tuple[Any, ...]
Derivative = Callable[[float, State], State]
Stepper = Callable[[Derivative, float, State, float], State]


def _euler(f: Derivative, t: float, y: State, dt: float) -> State:
    return tuple([a + dt * k for a, k in zip(y, f(t, y), strict=True)])


def _heun(f: Derivative, t: float, y: State, dt: float) -> State:
    k1 = f(t, y)
    k2 = f(t + dt, tuple([a + dt * k for a, k in zip(y, k1, strict=True)]))
    half = 0.5 * dt
    return tuple([a + half * (p + q) for a, p, q in zip(y, k1, k2, strict=True)])


def _rk4(f: Derivative, t: float, y: State, dt: float) -> State:
    half, sixth = 0.5 * dt, dt / 6
    k1 = f(t, y)
    k2 = f(t + half, tuple([a + half * k for a, k in zip(y, k1, strict=True)]))
    k3 = f(t + half, tuple([a + half * k for a, k in zip(y, k2, strict=True)]))
    k4 = f(t + dt, tuple([a + dt * k for a, k in zip(y, k3, strict=True)]))
    return tuple(
        [a + sixth * (p + 2 * (q + r) + s) for a, p, q, r, s in zip(y, k1, k2, k3, k4, strict=True)]
    )


_C = (0.0, 1 / 5, 3 / 10, 4 / 5, 8 / 9, 1.0, 1.0)
DP_STAGES: tuple[tuple[float, ...], ...] = (
    (),
    (1 / 5,),
    (3 / 40, 9 / 40),
    (44 / 45, -56 / 15, 32 / 9),
    (19372 / 6561, -25360 / 2187, 64448 / 6561, -212 / 729),
    (9017 / 3168, -355 / 33, 46732 / 5247, 49 / 176, -5103 / 18656),
    (35 / 384, 0.0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84),
)
_E = (71 / 57600, 0.0, -71 / 16695, 71 / 1920, -17253 / 339200, 22 / 525, -1 / 40)
SETTINGS = 1e-6, 1e-9, 10_000  # relative and absolute tolerance, inner steps
_RTOL, _ATOL, _MAX_INNER = SETTINGS
DP_A = np.array([[*row, *[0.0] * (7 - len(row))] for row in DP_STAGES])
DP_C, DP_E = np.array(_C), np.array(_E)

# SDIRK4 of Hairer and Wanner, Solving Ordinary Differential Equations II, table IV.6.5: order 4
# with an estimate of order 3, L-stable and stiffly accurate. All diagonal entries are GAMMA.
GAMMA = 0.25
SDIRK_A = np.array(
    [
        [1 / 4, 0, 0, 0, 0],
        [1 / 2, 1 / 4, 0, 0, 0],
        [17 / 50, -1 / 25, 1 / 4, 0, 0],
        [371 / 1360, -137 / 2720, 15 / 544, 1 / 4, 0],
        [25 / 24, -49 / 48, 125 / 16, -85 / 12, 1 / 4],
    ]
)
SDIRK_C = np.array([1 / 4, 3 / 4, 11 / 20, 1 / 2, 1])
SDIRK_E = SDIRK_A[4] - np.array([59 / 48, -17 / 96, 225 / 32, -85 / 12, 0])


class DormandPrince:
    """RK45 with error control inside each model step; remembers its last inner step size."""

    def __init__(self) -> None:
        self.size = float("inf")

    def __call__(self, f: Derivative, t: float, y: State, dt: float) -> State:
        if not y:
            return y
        done = 0.0
        failure: Exception | None = None  # of the last trial
        for _ in range(_MAX_INNER):
            h = min(self.size, dt - done)
            if h <= dt * 1e-12:  # not the end of the step, which is found below
                if failure is not None:  # the model fails here with any step
                    raise failure
                break
            stages: list[State] = [f(t + done, y)]  # accepted values: an error here is real
            try:
                point = self._stages(f, t + done, y, h, stages)
            except (ArithmeticError, ValueError) as raised:
                failure, self.size = raised, h / 4
                continue
            error = 0.0
            wrong = False
            for i, (a, b) in enumerate(zip(y, point, strict=True)):
                estimate = h * sum(w * k[i] for w, k in zip(_E, stages, strict=True))
                scale = _ATOL + _RTOL * np.maximum(np.abs(a), np.abs(b))
                ratio = np.abs(estimate) / scale
                # Runs that already failed (not finite) must not stall the others.
                wrong = wrong or bool(np.any(np.isfinite(a) & ~np.isfinite(ratio)))
                error = max(error, float(np.max(np.where(np.isfinite(ratio), ratio, 0.0))))
            if wrong:
                self.size = h / 4
                continue
            failure = None
            if error <= 1:
                done += h
                y = point
            grow = min(5.0, max(0.2, 0.9 * error**-0.2)) if error > 0 else 5.0
            # A step cut short by the end of the model step says nothing about the limit.
            self.size = h * grow if error > 1 else max(self.size, h * grow)
            if done >= dt * (1 - 1e-12):
                return y
        raise SimulationError(
            f"rk45 needs more than {_MAX_INNER:,} inner steps near time {t + done:g}: "
            "the model may be diverging, or stiff: then use the method stiff"
        )

    @staticmethod
    def _stages(f: Derivative, t: float, y: State, h: float, stages: list[State]) -> State:
        """Append the stages after the first, and return the solution of order 5."""
        point = y
        for c, row in zip(_C[1:], DP_STAGES[1:], strict=True):
            point = tuple(
                [
                    a + h * sum(w * k[i] for w, k in zip(row, stages, strict=True))
                    for i, a in enumerate(y)
                ]
            )
            stages.append(f(t + c * h, point))
        return point


class Stiff:
    """Implicit steps with error control, for a single run.

    The Jacobian comes from finite differences. The step size remains large where a fast process
    has reached its balance, which is what explicit methods cannot do.
    """

    def __init__(self) -> None:
        self.size = float("inf")

    def __call__(self, f: Derivative, t: float, y: State, dt: float) -> State:
        if not y:
            return y

        def rates(at: float, state: np.ndarray) -> np.ndarray:
            return np.array(f(at, tuple(state.tolist())))

        level = np.array(y, dtype=float)
        done, jacobian = 0.0, None
        for _ in range(_MAX_INNER):
            h = min(self.size, dt - done)
            if h <= dt * 1e-12:
                break
            now = t + done
            if jacobian is None:
                jacobian = self._jacobian(rates, now, level)
            matrix = np.eye(len(level)) - h * GAMMA * jacobian
            stages = np.zeros((5, len(level)))
            slow, point = False, level
            for s in range(5):
                base = level + h * (SDIRK_A[s, :s] @ stages[:s])
                guess = h * GAMMA * stages[s - 1] if s else np.zeros(len(level))
                found = self._newton(rates, now + SDIRK_C[s] * h, level, base, guess, matrix, h)
                if found is None:
                    break
                z, turns = found
                slow = slow or turns > 3
                stages[s], point = z / (h * GAMMA), base + z
            else:
                error = self._error(np.linalg.solve(matrix, h * (SDIRK_E @ stages)), level, point)
                grow = min(5.0, max(0.2, 0.9 * error**-0.25)) if error > 0 else 5.0
                if error > 1:
                    self.size = h * grow
                    continue
                done += h
                level = point
                self.size = max(self.size, h * grow) if grow > 1.2 else min(self.size, h)
                if slow or grow < 1:
                    jacobian, self.size = None, h * grow
                if done >= dt * (1 - 1e-12):
                    return tuple(level.tolist())
                continue
            self.size, jacobian = h / 4, None  # Newton's method did not converge
        raise SimulationError(
            f"stiff needs more than {_MAX_INNER:,} inner steps near time {t + done:g}: "
            "the model may be diverging or change abruptly"
        )

    def _newton(
        self,
        rates: Callable[..., np.ndarray],
        t: float,
        level: np.ndarray,
        base: np.ndarray,
        z: np.ndarray,
        matrix: np.ndarray,
        h: float,
    ) -> tuple[np.ndarray, int] | None:
        """Solve one stage. None if the iteration does not converge or leaves the domain."""
        for turn in range(8):
            try:
                rate = rates(t, base + z)
            except (ArithmeticError, ValueError):
                return None
            change = np.linalg.solve(matrix, h * GAMMA * rate - z)
            z = z + change
            if not np.isfinite(change).all():
                return None
            if self._error(change, level, base + z) < 1e-3:
                return z, turn
        return None

    @staticmethod
    def _jacobian(rates: Callable[..., np.ndarray], t: float, y: np.ndarray) -> np.ndarray:
        base = rates(t, y)
        columns = []
        for i in range(len(y)):
            moved = y.copy()
            moved[i] += 1.5e-8 * max(abs(y[i]), 1e-5)
            columns.append((rates(t, moved) - base) / (moved[i] - y[i]))
        return np.stack(columns, axis=1)

    @staticmethod
    def _error(change: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
        scale = _ATOL + _RTOL * np.maximum(np.abs(a), np.abs(b))
        ratio = np.abs(change) / scale
        return float(np.max(np.where(np.isfinite(ratio), ratio, 0.0)))


def make_stepper(method: Method) -> Stepper:
    if method == "rk45":
        return DormandPrince()
    if method == "stiff":
        return Stiff()
    return {"euler": _euler, "heun": _heun, "rk4": _rk4}[method]
