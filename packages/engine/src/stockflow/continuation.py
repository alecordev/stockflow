"""Tipping points: how the steady states of a model change while one constant varies.

A steady state is followed as a curve through states and values of the constant, so the curve can
turn back where a steady state is lost (pseudo-arclength continuation). Its steady states come from
the search of ``symbolic.equilibria``, and so do the rules about which models have any.

Coordinates: ``u = (z, s)`` with ``z`` the stocks divided by their typical size, and ``s`` from 0
to 1 between the ends of the range. Totals that no flow can change keep their initial value.
"""

from __future__ import annotations

import math
import time as clock
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np

from .compiler import CompiledModel
from .errors import Issue, ModelError, StockflowError
from .expressions import names
from .integrate import DP_E, DP_STAGES
from .simulate import merge_constants
from .symbolic import WIDER, _conserved, _Jacobian, _Search, _System, _system, classify

# Lengths are in the coordinates above.
_FIRST_STEP, _LONGEST, _SHORTEST = 0.01, 0.025, 1e-5
_CORNER = 1e-4  # below this length a sharp bend is a kink of an equation, not a step too long
_MOST_STEPS = 3000
_FAR = 1e4
_LOST_CYCLE = 1e3  # beyond this many typical sizes, a swing is growth without limit
_IRREGULAR = 16  # windows after which a bounded swing counts as irregular
_GRID = 24  # values of the constant at which oscillations are simulated
#: Irregular, so that they do not fall on a round value where the behaviour changes.
_SEEDS = (0.4871, 0.0313, 0.9687, 0.2619, 0.7433, 0.1427, 0.8719)

Kind = Literal["fold", "hopf", "branch"]


@dataclass(slots=True)
class _Place:
    """A steady state on a curve, with the direction of the curve."""

    u: np.ndarray
    tangent: np.ndarray  # unit vector in weighted coordinates, see `_weights`
    turn: float  # determinant that changes its sign where curves cross
    growing: int  # eigenvalues with a positive real part
    eigenvalues: list[complex]
    stability: str

    @property
    def s(self) -> float:
        return float(self.u[-1])


@dataclass(slots=True)
class _Event:
    kind: Kind
    place: _Place
    before: _Place
    after: _Place


@dataclass(slots=True)
class _Curve:
    places: list[_Place]
    events: list[_Event] = field(default_factory=list)


def _weights(u: np.ndarray) -> np.ndarray:
    """Large stocks count relative to their size."""
    result: np.ndarray = 1.0 / np.maximum(1.0, np.abs(u))
    result[-1] = 1.0
    return result


def _distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs((a - b) * _weights(a)).max())


class _Slopes(_Jacobian):
    """Derivatives that stay fast in large models, because tracing needs them often."""

    def __init__(self, system: _System) -> None:
        super().__init__(system)
        if self.links is not None and len(self.links) > 300:
            self.links = None  # differences need one vectorised call instead


def _silent(count: int) -> Callable[[Any], tuple[Any, ...]]:
    """A population or process that no flow depends on."""
    return lambda _: (np.float64(0),) * count


class _Flow:
    """Net flows as a function of the stocks and one constant."""

    def __init__(
        self,
        compiled: CompiledModel,
        parameter: str,
        low: float,
        high: float,
        overrides: Mapping[str, float],
    ) -> None:
        self.compiled, self.parameter, self.low, self.high = compiled, parameter, low, high
        self.constants = merge_constants(compiled, overrides)
        current = self.constants[parameter]
        self.base = current if low <= current <= high else (low + high) / 2
        self.overrides = dict(overrides)
        self.system = _system(compiled, {**overrides, parameter: self.base})
        self.jacobian = _Slopes(self.system)
        self.scale = self.system.typical
        self.size = len(self.system.stocks)
        self.floors = np.array([compiled.nodes[s].non_negative for s in self.system.stocks])
        self.pace = 0.0
        self.at: float | None = None
        self.varying_laws = False
        self.unbounded = False  # some oscillation grew without limit
        self.laws = np.empty((0, self.size))
        self.basis = np.eye(self.size)

    # -- the model at one value of the constant ------------------------------------------

    def value(self, s: float) -> float:
        if s in (0, 1):
            return self.high if s else self.low
        value = self.low + s * (self.high - self.low)
        return 0.0 if abs(value) < 1e-10 * (self.high - self.low) else value

    def start(self, value: Any) -> tuple[dict[str, Any], np.ndarray]:
        """Quantities that do not change during a run, and the initial stocks. Vectorised."""
        compiled = self.compiled
        constants = {k: np.float64(v) for k, v in self.constants.items()}
        constants[self.parameter] = value
        span = compiled.model.time
        noise = tuple(np.float64(0) for _ in compiled.ids("noise"))
        groups = [_silent(len(g.outputs)) for g in compiled.groups]
        program = compiled.program(vector=True, start_only=True)
        with np.errstate(all="ignore"):
            stocks, *_, fixed = program.factory(
                tuple(constants[i] for i in compiled.ids("constant")),
                noise,
                float(span.start),
                float(span.stop),
                float(span.step),
                groups,
            )
        first = np.array(np.broadcast_arrays(*stocks, value)[:-1], dtype=float)
        return constants | dict(zip(compiled.fixed, fixed, strict=True)), first

    def move(self, s: float) -> None:
        if s != self.at:
            fixed, first = self.start(np.float64(self.value(s)))
            self.system.fixed.update(fixed)
            self.system.first = first
            self.at = s
            if self.varying_laws:
                self.set_laws(_conserved(self.system))

    def set_laws(self, laws: np.ndarray) -> None:
        self.laws = laws
        if len(laws):
            self.basis = np.linalg.svd(laws, full_matrices=True)[2][len(laws) :].T
        else:
            self.basis = np.eye(self.size)

    def find_laws(self) -> None:
        """Totals that never change, for a general value of the constant."""
        self.system.typical = self.scale
        found = []
        for s in _SEEDS[:3]:
            self.move(s)
            found.append(_conserved(self.system))
        fewest = min(found, key=len)
        same = [w.T @ w for w in found if len(w) == len(fewest)]
        if len(fewest) and any(np.abs(p - same[0]).max() > 1e-7 for p in same):
            self.varying_laws = True
            self.at = None
        self.set_laws(fewest)

    # -- equations of the curve ------------------------------------------------------------

    def residual(self, u: np.ndarray) -> np.ndarray:
        """Net flows, and the distance from the totals of the initial state."""
        self.move(float(u[-1]))
        state = self.scale * u[:-1]
        result: np.ndarray = self.system.rates(state[None, :])[0] / self.scale
        if len(self.laws):
            away = self.laws @ (u[:-1] - self.system.first / self.scale)
            result = result - self.pace * (away @ self.laws)
        return result

    def slopes(self, u: np.ndarray) -> np.ndarray:
        """Derivatives of the net flows with respect to the stocks, in scaled units."""
        self.move(float(u[-1]))
        full: np.ndarray = self.jacobian(self.scale * u[:-1])
        scaled: np.ndarray = full * self.scale[None, :] / self.scale[:, None]
        return scaled

    def derivatives(self, u: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """All derivatives of the residual, and those of the net flows alone."""
        plain = self.slopes(u)
        matrix = plain - self.pace * (self.laws.T @ self.laws) if len(self.laws) else plain
        h = 1e-6
        ahead, behind = u.copy(), u.copy()
        ahead[-1] += h
        behind[-1] -= h
        up, down = self.residual(ahead), self.residual(behind)
        change = (up - down) / (2 * h)
        if not np.isfinite(change).all():  # an end of the range may be the end of the domain
            here = self.residual(u)
            change = (up - here) / h if np.isfinite(up).all() else (here - down) / h
        return np.column_stack([matrix, change]), plain

    def correct(
        self, guess: np.ndarray, normal: np.ndarray, weights: np.ndarray
    ) -> np.ndarray | None:
        """Newton's method for the curve, within the plane through ``guess``."""
        u: np.ndarray = guess.copy()
        for _ in range(10):
            with np.errstate(all="ignore"):
                rest = self.residual(u)
                if not np.isfinite(rest).all():
                    return None
                matrix = self.derivatives(u)[0]
                if not np.isfinite(matrix).all():
                    return None
                whole = np.vstack([matrix / weights, normal * self.pace])
                aside = self.pace * float(normal @ ((u - guess) * weights))
                try:
                    step = np.linalg.solve(whole, np.append(rest, aside)) / weights
                except np.linalg.LinAlgError:  # exactly on a crossing
                    exact = max(float(np.abs(rest).max()), abs(aside)) < 1e-12 * self.pace
                    return u if exact else None
            u -= step
            size = float(np.abs(step * weights).max())
            if not np.isfinite(size) or size > 1:
                return None
            if size < 1e-10:
                return u
        return u if size < 1e-8 else None

    def correct_at(self, z: np.ndarray, s: float) -> np.ndarray | None:
        """The steady state near ``z`` for one value of the constant."""
        guess = np.append(z, s)
        normal = np.zeros(len(guess))
        normal[-1] = 1.0
        found = self.correct(guess, normal, _weights(guess))
        if found is not None:
            found[-1] = s
        return found

    def place(self, u: np.ndarray, direction: np.ndarray) -> _Place | None:
        """Describe a point of the curve. ``direction`` (weighted) says which way is forward."""
        matrix, plain = self.derivatives(u)
        if not np.isfinite(matrix).all():
            return None
        scaled = matrix / _weights(u)
        tangent = np.linalg.svd(scaled)[2][-1]
        if tangent @ direction < 0:
            tangent = -tangent
        sign, size = np.linalg.slogdet(np.vstack([scaled / self.pace, tangent]))
        eigenvalues = np.linalg.eigvals(self.basis.T @ plain @ self.basis)
        clean, stability = classify(eigenvalues, self.limit(eigenvalues))
        growing = sum(v.real > 0 for v in clean)
        turn = float(sign * math.exp(min(max(size, -600.0), 600.0)))
        return _Place(u, tangent, turn, growing, clean, stability)

    def limit(self, eigenvalues: np.ndarray) -> float:
        size = max(float(np.abs(eigenvalues).max(initial=0.0)), self.pace)
        return (1e-9 if self.jacobian.exact else 1e-6) * size

    def allowed(self, u: np.ndarray) -> bool:
        return not np.any(u[:-1][self.floors] < -1e-9)

    def values(self, u: np.ndarray) -> dict[str, float]:
        state = self.scale * np.where(np.abs(u[:-1]) < 1e-9, 0.0, u[:-1])
        pairs = zip(self.system.stocks, state, strict=True)
        return {s: float(v) for s, v in pairs if not s.startswith("#")}


# -- following curves ----------------------------------------------------------------------


class _Tracer:
    def __init__(self, flow: _Flow, end: float) -> None:
        self.flow, self.end = flow, end
        self.curves: list[_Curve] = []
        self.out_of_time = False
        self.lost: list[float] = []  # where a curve could not be followed further
        self.far = False

    def late(self) -> bool:
        self.out_of_time = self.out_of_time or clock.monotonic() > self.end
        return self.out_of_time

    # -- one curve

    def add(self, u: np.ndarray, direction: np.ndarray | None = None, both: bool = True) -> None:
        """Follow the curve through ``u``, and those that cross it."""
        if self.late() or self.is_known(u):
            return
        if direction is None:
            direction = np.zeros(len(u))
            direction[-1] = 1.0
        origin = self.flow.place(u, direction)
        if origin is None:
            return
        ahead, closed = self.follow(origin)
        places = [origin, *ahead]
        if both and not closed:
            back = replace(origin, tangent=-origin.tangent)
            behind, _ = self.follow(back)
            # Directions of the second half point the other way.
            turned = [replace(p, tangent=-p.tangent, turn=-p.turn) for p in reversed(behind)]
            places = [*turned, *places]
        curve = _Curve(places)
        self.curves.append(curve)
        self.find_events(curve)
        for event in curve.events:
            if event.kind == "branch":
                self.switch(event.place)

    def follow(self, origin: _Place) -> tuple[list[_Place], bool]:
        """Places after ``origin``, and whether the curve closes on itself."""
        flow = self.flow
        found: list[_Place] = []
        here, length = origin, _FIRST_STEP
        travelled = 0.0
        met = False
        while len(found) < _MOST_STEPS and not self.late():
            weights = _weights(here.u)
            guess = here.u + length * here.tangent / weights
            u = flow.correct(guess, here.tangent, weights)
            if u is not None and _distance(here.u, u) > 3 * length:
                u = None
            if u is not None and not 0 <= u[-1] <= 1:
                bound = 0.0 if u[-1] < 0 else 1.0
                if abs(here.s - bound) < 1e-12:
                    return found, False
                share = (bound - here.s) / (u[-1] - here.s)
                last = flow.correct_at(here.u[:-1] + share * (u[:-1] - here.u[:-1]), bound)
                if last is not None and _distance(here.u, last) < 3 * length:
                    place = flow.place(last, here.tangent)
                    if place is not None and flow.allowed(last):
                        found.append(place)
                    return found, False
                u = None
            if u is not None and not flow.allowed(u):
                if length <= _CORNER:
                    return found, False  # an empty stock: the model goes no further
                u = None
            place = flow.place(u, here.tangent) if u is not None else None
            bend = float(place.tangent @ here.tangent) if place is not None else 0.0
            if place is None or (bend < 0.97 and length > _CORNER):
                length /= 2
                if length >= _SHORTEST:
                    continue
                place = self.turn_corner(here)
                if place is None:
                    if not self.empties(here):
                        self.lost.append(here.s)
                    return found, False
                length = _CORNER
            known = self.is_known(place.u)
            if known and met:  # merged with a curve that was followed before
                found.pop()
                return found, False
            met = known
            found.append(place)
            travelled += length
            gap = _distance(place.u, origin.u)
            back = len(found) > 5 and travelled > 4 * gap and gap < length
            if back and place.tangent @ origin.tangent > 0.9:
                found.append(origin)
                return found, True
            if np.abs(place.u[:-1]).max() > _FAR:
                self.far = True
                return found, False
            here = place
            if bend > 0.995:
                length = min(length * 1.5, _LONGEST)
        return found, False

    def empties(self, here: _Place) -> bool:
        """Whether a stock that was never negative runs empty just ahead."""
        z, change = here.u[:-1], here.tangent[:-1]
        return bool(np.any((z >= 0) & (z < 10 * _CORNER) & (change < 0)))

    def turn_corner(self, here: _Place) -> _Place | None:
        """Go on after a kink, where the curve may turn back at once.

        Lookups are made of straight pieces, so their models tip exactly at a kink. The equations
        just beyond it tell the new direction.
        """
        flow, weights = self.flow, _weights(here.u)
        if self.empties(here):
            return None  # the curve ends where it meets the one of the empty stock
        for length in (_CORNER, 10 * _CORNER):
            beyond = here.u + length * here.tangent / weights
            matrix = flow.derivatives(beyond)[0]
            if not np.isfinite(matrix).all():
                return None
            fresh = np.linalg.svd(matrix / weights)[2][-1]
            for direction in (fresh, -fresh):
                u = flow.correct(here.u + length * direction / weights, direction, weights)
                if u is None or not 0 <= u[-1] <= 1 or not flow.allowed(u):
                    continue
                moved = (u - here.u) * weights
                size = float(np.linalg.norm(moved))
                # Not back along the way that was just followed.
                if not 0.3 * length < size < 3 * length or moved @ here.tangent < -0.999 * size:
                    continue
                place = flow.place(u, moved)
                if place is not None:
                    return place
        return None

    # -- what happens along it

    def between(self, a: _Place, b: _Place, share: float) -> _Place | None:
        """The place of the curve at a share of the way from ``a`` to ``b``."""
        weights = _weights(a.u)
        chord = (b.u - a.u) * weights
        length = float(np.linalg.norm(chord))
        if length == 0:
            return a
        u = self.flow.correct(a.u + share * (b.u - a.u), chord / length, weights)
        if u is None or _distance(a.u, u) > 3 * length:
            return None
        place = self.flow.place(u, chord)
        # Near a crossing, Newton's method may land on the other curve.
        aligned = place is not None and place.tangent @ chord > 0.5 * length
        return place if aligned else None

    def find_events(self, curve: _Curve) -> None:
        result = [curve.places[0]]
        for a, b in zip(curve.places, curve.places[1:], strict=False):
            events = self.inspect(a, b)
            curve.events += events
            result += [e.place for e in events]
            result.append(b)
        curve.places = result

    def inspect(self, a: _Place, b: _Place) -> list[_Event]:
        fold = a.tangent[-1] * b.tangent[-1] < 0
        branch = a.turn * b.turn < 0
        change = abs(a.growing - b.growing)
        if not fold and not branch and not change:
            return []
        kind: Kind | None = None
        if fold and not branch and change == 1:
            kind = "fold"
        elif branch and not fold and change == 1:
            kind = "branch"
        elif change == 2 and not fold and not branch:
            kind = "hopf"
        length = _distance(a.u, b.u)
        if kind is None and length > 1e-6:  # more than one event: look at the halves
            for share in (0.5, 0.37, 0.71):
                middle = self.between(a, b, share)
                if middle is not None and 0 < _distance(a.u, middle.u) < length:
                    return [*self.inspect(a, middle), *self.inspect(middle, b)]
        if kind is None:
            if branch:
                kind = "branch"
            elif fold:
                kind = "fold"
            elif change > 1:
                kind = "hopf"
            else:
                return []  # an eigenvalue that only touches zero
        place = self.locate(a, b, kind)
        if kind == "hopf" and not any(
            v.imag > 0 and abs(v.real) < 1e-3 * self.flow.pace + 1e-2 * abs(v.imag)
            for v in place.eigenvalues
        ):
            kind = "branch"  # two real eigenvalues change sign together
        return [_Event(kind, place, a, b)]

    def locate(self, a: _Place, b: _Place, kind: Kind) -> _Place:
        """The zero of the quantity that changes sign.

        The bracket moves with each step. Close to a crossing, Newton's method needs guesses that
        are much nearer to the curve than the crossing is.
        """

        def test(place: _Place) -> float:
            if kind == "fold":
                return float(place.tangent[-1])
            if kind == "branch":
                return place.turn
            turning = [v.real for v in place.eigenvalues if v.imag > 0]
            return min(turning or [v.real for v in place.eigenvalues], key=abs)

        first, last = a, b
        jump = float(np.abs(a.tangent - b.tangent).max())
        if kind == "fold" and jump > 0.1 and _distance(a.u, b.u) < 1e-3:
            kink = self.corner(a, b)
            if kink is not None:
                return replace(kink, stability="neutral")
        at_a, at_b = test(a), test(b)
        small = 1e-13 * max(abs(at_a), abs(at_b))
        # Weights of the ends, halved while the same end stays (the Illinois method).
        left, right = at_a, at_b
        for _ in range(80):
            if _distance(a.u, b.u) < 1e-11 or min(abs(at_a), abs(at_b)) <= small:
                break
            share = left / (left - right) if left * right < 0 else 0.5
            share = min(max(share, 1e-3), 1 - 1e-3)
            tries = (self.between(a, b, x) for x in (share, 0.5, 0.37, 0.71, 0.13, 0.88))
            middle = next((m for m in tries if m is not None), None)
            if middle is None:
                break
            value = test(middle)
            if value * at_a > 0:
                a, at_a, left, right = middle, value, value, right / 2
            else:
                b, at_b, right, left = middle, value, value, left / 2
        if kind == "fold" and abs(at_a - at_b) > 0.01:  # a kink: the direction jumps
            outward = first.tangent[-1] > 0
            best = max((a, b), key=lambda p: p.s if outward else -p.s)
        else:
            best = a if abs(at_a) <= abs(at_b) else b
            share = at_a / (at_a - at_b) if at_a * at_b < 0 else 0.0
            if abs(at_a - at_b) > 0 and min(abs(at_a), abs(at_b)) > small:
                best = replace(best, u=a.u + share * (b.u - a.u))
        if kind == "branch":  # where two curves cross, the equations do not tell which is which
            tangent = first.tangent + last.tangent
            best = replace(best, tangent=tangent / np.linalg.norm(tangent))
        # What is zero in theory is a rounding error in practice.
        return replace(best, stability="neutral")

    def corner(self, a: _Place, b: _Place) -> _Place | None:
        """Where the straight continuations of two places meet, if that is a steady state."""
        weights = _weights(a.u)
        matrix = np.column_stack([a.tangent / weights, b.tangent / _weights(b.u)])
        steps = np.linalg.lstsq(matrix, b.u - a.u, rcond=None)[0]
        u = a.u + steps[0] * a.tangent / weights
        near = _distance(a.u, u) < 5 * _distance(a.u, b.u) and 0 <= u[-1] <= 1
        if not near or np.abs(self.flow.residual(u)).max() > 1e-8 * self.flow.pace:
            return None
        return replace(a, u=u)

    def switch(self, crossing: _Place) -> None:
        """Follow the other curve through a crossing."""
        flow, weights = self.flow, _weights(crossing.u)
        matrix = flow.derivatives(crossing.u)[0] / weights
        if not np.isfinite(matrix).all():
            return
        plane = np.linalg.svd(matrix)[2][-2:]  # the directions of both curves lie in it
        across = plane - np.outer(plane @ crossing.tangent, crossing.tangent)
        aside = across[int(np.linalg.norm(across, axis=1).argmax())]
        aside = aside / np.linalg.norm(aside)
        for direction in (aside, -aside):
            for length in (0.02, 0.005, 0.001):
                u = flow.correct(crossing.u + length * direction / weights, direction, weights)
                if u is not None and _distance(crossing.u, u) < 5 * length:
                    if 0 <= u[-1] <= 1 and flow.allowed(u):
                        self.add(u, (u - crossing.u) * weights)
                    break

    def is_known(self, u: np.ndarray) -> bool:
        """Whether a curve that was already followed goes through ``u``."""
        for curve in self.curves:
            points = np.array([p.u for p in curve.places])
            if len(points) == 1:
                if _distance(u, points[0]) < 1e-6:
                    return True
                continue
            weights = _weights(u)
            scaled, target = points * weights, u * weights
            chords = np.diff(scaled, axis=0)
            lengths = np.maximum((chords**2).sum(axis=1), 1e-300)
            shares = (((target - scaled[:-1]) * chords).sum(axis=1) / lengths).clip(0, 1)
            nearest = scaled[:-1] + shares[:, None] * chords
            distances = np.abs(nearest - target).max(axis=1)
            for i in np.argsort(distances)[:4]:
                if distances[i] > 0.02:
                    break
                if distances[i] < 1e-9:
                    return True
                found = self.between(curve.places[i], curve.places[i + 1], float(shares[i]))
                if found is not None and _distance(u, found.u) < 1e-6:
                    return True
        return False

    # -- questions about the picture

    def states(self, s: float) -> list[_Place]:
        """The steady states at one value of the constant."""
        found: list[_Place] = []
        for curve in self.curves:
            for a, b in zip(curve.places, curve.places[1:], strict=False):
                if not min(a.s, b.s) <= s <= max(a.s, b.s) or a.s == b.s:
                    continue
                share = (s - a.s) / (b.s - a.s)
                u = self.flow.correct_at(a.u[:-1] + share * (b.u[:-1] - a.u[:-1]), s)
                if u is None or any(_distance(u, p.u) < 1e-6 for p in found):
                    continue
                if (place := self.flow.place(u, b.tangent)) is not None:
                    found.append(place)
        return found


def _seeds(flow: _Flow, end: float) -> tuple[list[np.ndarray], bool, bool]:
    """Steady states at several values: the states, whether all were searched, and whether some
    have neighbours at the same value."""
    system = flow.system
    base = (flow.base - flow.low) / (flow.high - flow.low)
    # The second pass looks for states far from those that a run visits, once.
    values = [base, base, *(s for s in _SEEDS if abs(s - base) > 1e-3)]
    states: list[tuple[int, float, np.ndarray]] = []
    typical, families, complete = flow.scale, False, True
    for index, s in enumerate(values):
        now = clock.monotonic()
        if now > end:
            complete = False
            break
        if index > 1:
            try:
                other = _system(flow.compiled, {**flow.overrides, flow.parameter: flow.value(s)})
            except StockflowError:
                continue  # this value cannot be simulated at all
            system.first, system.last, system.typical = other.first, other.last, other.typical
            system.fixed.update(other.fixed)
        seen = system.typical
        if index == 1:
            system.typical = WIDER * seen
        search = _Search(system, flow.jacobian)
        if search.basis.shape[1] == 0:
            if index == 0:
                message = "no stock ever changes, so every state is a steady state"
                raise ModelError([Issue("", message)])
            continue
        if index != 1:
            flow.pace = max(flow.pace, search.pace)
        complete &= search.explore(now + (end - now) / (len(values) - index) * 1.5)
        for state, eigenvalues in search.found:
            matrix = search.slopes(search.position(state))
            singular = np.linalg.svd(matrix, compute_uv=False)
            if singular[-1] > 1e-7 * max(singular[0], search.pace):
                states.append((int((eigenvalues.real > 0).sum()), s, state))
        system.typical = seen
        families |= search.families
        typical = np.maximum(typical, system.typical)
    flow.scale, flow.at = typical, None
    flow.pace = flow.pace or 1.0
    states.sort(key=lambda item: item[0])  # the stable ones first, in case time runs out
    return [np.append(state / typical, s) for _, s, state in states], complete, families


# -- oscillations --------------------------------------------------------------------------


@dataclass(slots=True)
class _Orbit:
    s: float
    state: np.ndarray  # in units of the typical size
    low: np.ndarray
    high: np.ndarray


def _turning_values(
    y: np.ndarray, new: np.ndarray, slope: np.ndarray, end: np.ndarray
) -> Iterable[np.ndarray]:
    """Values where the cubic through one step has its extremes. Slopes are per step."""
    a, b, c = 3 * (slope + end - 2 * (new - y)), 2 * (3 * (new - y) - 2 * slope - end), slope
    with np.errstate(all="ignore"):
        root = np.sqrt(b * b - 4 * a * c)
        for x in ((-b + root) / (2 * a), (-b - root) / (2 * a), -c / b):
            value = y + x * (c + x * (b / 2 + x * a / 3))
            yield np.where((x > 0) & (x < 1) & np.isfinite(value), value, y)


def _attractors(
    flow: _Flow, starts: Sequence[tuple[float, np.ndarray]], period: float, end: float, tight: float
) -> tuple[list[_Orbit], bool]:
    """Where the system goes from each start, all advanced together with a common step.

    Only lasting oscillations are returned. The flag tells whether all of them settled in time.
    """
    values = np.array([flow.value(s) for s, _ in starts])
    fixed, _ = flow.start(values)
    flow.system.fixed.update(fixed)
    flow.at = None  # the fixed values are now those of many runs
    scale, floors = flow.scale, flow.floors
    y = np.array([z for _, z in starts])
    places = np.array([s for s, _ in starts])
    active = np.arange(len(starts))
    result: list[_Orbit] = []

    def rates(z: np.ndarray) -> np.ndarray:
        found = np.empty_like(z)
        for i, column in enumerate(flow.system.evaluate(z * scale)[0]):
            found[:, i] = column
        found /= scale
        return found

    k = rates(y)
    t, h, window = 0.0, period / 100, 4.0 * period
    until = window
    low, high = y.copy(), y.copy()
    trail: list[np.ndarray] = []  # lowest and highest values, window by window

    def keep(mask: np.ndarray) -> None:
        nonlocal y, k, active, low, high, trail
        y, k, active, low, high = y[mask], k[mask], active[mask], low[mask], high[mask]
        trail = [row[mask] for row in trail]
        if len(active):
            fixed, _ = flow.start(values[active])
            flow.system.fixed.update(fixed)

    while len(active):
        if clock.monotonic() > end:
            return result, False
        stages = [k]
        with np.errstate(all="ignore"):
            for row in DP_STAGES[1:]:
                new = y + h * sum(a * stage for a, stage in zip(row, stages, strict=True))
                stages.append(rates(new))
            error = h * sum(e * stage for e, stage in zip(DP_E, stages, strict=True))
            allowance = 1e-8 + 1e-6 * np.maximum(np.abs(y), np.abs(new))
            ratio = float(np.max(np.abs(error) / allowance))
        if not math.isfinite(ratio):
            h /= 4
            if h < 1e-12 * period:
                keep(np.isfinite(rates(y)).all(axis=1) & (np.abs(y).max(axis=1) < 1e3))
                if h < 1e-13 * period:
                    return result, False
            continue
        if ratio > 1:
            h *= max(0.2, 0.9 * ratio**-0.2)
            continue
        turns = bool((k * stages[-1] < 0).any())
        for extreme in (new, *(_turning_values(y, new, h * k, h * stages[-1]) if turns else ())):
            low, high = np.minimum(low, extreme), np.maximum(high, extreme)
        y, k, t = new, stages[-1], t + h
        if floors.any():
            y = np.where(floors & (y < 0), 0.0, y)
        h *= min(5.0, 0.9 * max(ratio, 1e-10) ** -0.2)
        h = min(h, period)
        if t < until:
            continue
        window *= 1.05  # the period may be much longer than near the steady state
        until += window
        trail.append(np.hstack([low, high]))
        low, high = y.copy(), y.copy()
        size = np.abs(trail[-1]).max(axis=1)
        gone = size > _LOST_CYCLE
        flow.unbounded |= bool(gone.any())
        if len(trail) < 3:
            keep(~gone)
            continue
        half = y.shape[1]
        widths = np.array([(row[:, half:] - row[:, :half]).max(axis=1) for row in trail])
        still = (widths[-2:] < 1e-4 * np.maximum(size, 1e-3)).all(axis=0)
        earlier = np.abs(trail[-2] - trail[-3]).max(axis=1)
        drift = np.abs(trail[-1] - trail[-2]).max(axis=1)
        # What is still to come if the changes go on shrinking at the same rate.
        shrink = np.minimum(drift / np.maximum(earlier, 1e-300), 1.0)
        rest = drift * shrink / np.maximum(1 - shrink, 1e-9)
        settled = (rest < tight * widths[-1]) | (drift < 3e-6 * np.maximum(size, widths[-1]))
        ranges = trail[-1].copy()
        if len(trail) >= _IRREGULAR:
            # Neither settling nor growing: an irregular oscillation, seen over many windows.
            rising = (np.diff(widths, axis=0) > 0).mean(axis=0)
            wild = (rising > 0.25) & (rising < 0.75) & ~settled
            recent = np.array(trail[-_IRREGULAR // 2 :])
            ranges[wild, :half] = recent[:, wild, :half].min(axis=0)
            ranges[wild, half:] = recent[:, wild, half:].max(axis=0)
            settled |= wild
        for i in np.flatnonzero(settled & ~still & ~gone):
            place = float(places[active[i]])
            result.append(_Orbit(place, y[i], ranges[i, :half], ranges[i, half:]))
        keep(~(settled | gone | still))
    return result, True


def _unstable_pieces(tracer: _Tracer) -> list[list[_Place]]:
    """Parts of curves from which the system spirals away, between events."""
    pieces: list[list[_Place]] = []
    for curve in tracer.curves:
        piece: list[_Place] = []
        special = {id(e.place) for e in curve.events}
        for place in curve.places:
            if id(place) in special:
                if piece:
                    pieces.append(piece)
                piece = []
            elif place.growing >= 2:
                piece.append(place)
        if piece:
            pieces.append(piece)
    return [p for p in pieces if any(v.imag > 0 and v.real > 0 for q in p for v in q.eigenvalues)]


def _find_cycles(tracer: _Tracer, end: float) -> tuple[list[_Orbit], bool]:
    flow = tracer.flow
    pieces = _unstable_pieces(tracer)
    if not pieces:
        return [], True
    hopfs = [e.place.s for c in tracer.curves for e in c.events if e.kind == "hopf"]
    whole = sum(abs(p[-1].s - p[0].s) for p in pieces) or 1.0
    orbits: list[_Orbit] = []
    complete = True
    for number, piece in enumerate(pieces):
        first, last = sorted((piece[0].s, piece[-1].s))
        near = [h for h in hopfs if first - _LONGEST <= h <= last + _LONGEST]
        left = min((h for h in near if h <= first), default=first)
        right = max((h for h in near if h >= last), default=last)
        count = max(6, round(_GRID * (last - first) / whole))
        # Close to a Hopf point the size changes like a square root.
        x = (np.arange(count) + 1.5) / (count + 2)
        if left in near and right in near:
            x = (1 - np.cos(np.pi * x)) / 2
        elif left in near:
            x = x**2
        elif right in near:
            x = 1 - (1 - x) ** 2
        starts, longest = [], 0.0
        for s in left + (right - left) * x:
            nearest = min(piece, key=lambda p: abs(p.s - s))
            u = flow.correct_at(nearest.u[:-1], float(s))
            place = flow.place(u, nearest.tangent) if u is not None else None
            if u is None or place is None or place.growing < 2:
                continue
            flow.move(float(s))
            reduced = flow.basis.T @ flow.slopes(u) @ flow.basis
            powers, vectors = np.linalg.eig(reduced)
            fastest = int(powers.real.argmax())
            aside = np.real(flow.basis @ vectors[:, fastest])
            aside = aside / np.abs(aside).max()
            kick = 0.02 * aside * max(1.0, float(np.abs(u[:-1]).max()))
            state = u[:-1] + kick
            if flow.floors.any():
                state = np.where(flow.floors, np.maximum(state, 0.0), state)
            starts.append((float(s), state))
            turning = [v.imag for v in place.eigenvalues if v.imag > 0 and v.real > 0]
            if turning:
                longest = max(longest, 2 * math.pi / min(turning[0], 1e3 * flow.pace))
        if not starts:
            continue
        now = clock.monotonic()
        share = now + (end - now) / (len(pieces) - number)
        period = longest or 2 * math.pi / flow.pace
        found, done = _attractors(flow, starts, period, now + 0.7 * (share - now), 1e-3)
        complete &= done
        orbits += found
        # An oscillation can also exist beyond a Hopf point, next to a stable steady state.
        found.sort(key=lambda o: o.s)
        for edge, sign in ((left, -1), (right, 1)):
            if edge not in near or not found:
                continue
            seed = found[0] if sign < 0 else found[-1]
            beyond = edge + sign * (right - left) * np.array([0.01, 0.03, 0.07, 0.15, 0.3, 0.6])
            more = [(float(s), seed.state) for s in beyond if 0 <= s <= 1]
            if more:
                now = clock.monotonic()
                extra, _ = _attractors(flow, more, period, now + (share - now) / 2, 1e-5)
                orbits += extra
    unique: dict[float, _Orbit] = {}
    for orbit in orbits:
        same = next((s for s in unique if abs(s - orbit.s) < 1e-9), None)
        if (
            same is None
            or (orbit.high - orbit.low).max() > (unique[same].high - unique[same].low).max()
        ):
            unique[orbit.s if same is None else same] = orbit
    return sorted(unique.values(), key=lambda o: o.s), complete


# -- words ---------------------------------------------------------------------------------


def _shown(value: float) -> str:
    return f"{value:.4g}"


def _describe(flow: _Flow, place: _Place) -> str:
    values = list(flow.values(place.u).items())
    text = ", ".join(f"{k} = {_shown(v)}" for k, v in values[:3])
    return text + (" and so on" if len(values) > 3 else "")


class _Writer:
    """Explains events in terms of what a modeller sees."""

    def __init__(self, tracer: _Tracer, orbits: Sequence[_Orbit]) -> None:
        self.tracer, self.flow, self.orbits = tracer, tracer.flow, orbits
        events = sorted(e.place.s for c in tracer.curves for e in c.events)
        ends = [p.s for c in tracer.curves for p in (c.places[0], c.places[-1])]
        self.marks = sorted({0.0, 1.0, *events, *ends})

    def aside(self, s: float, sign: int, most: float = 1e-3) -> float:
        """A value just next to ``s``, before anything else happens."""
        others = [abs(m - s) for m in self.marks if (m - s) * sign > 1e-9]
        return s + sign * min(most, min(others, default=0.0) / 2)

    def oscillates(self, s: float) -> bool:
        before = [o.s for o in self.orbits if o.s <= s]
        after = [o.s for o in self.orbits if o.s >= s]
        return bool(before and after) and after[0] - before[-1] < 0.2

    def next_state(self, s: float, place: _Place) -> str:
        """Where the system goes when its steady state is gone at ``s``."""
        others = [p for p in self.tracer.states(s) if p.stability == "stable"]
        if others:
            nearest = min(others, key=lambda p: _distance(place.u, p.u))
            return f"the system jumps to another one, near {_describe(self.flow, nearest)}"
        if self.oscillates(s):
            return "the system starts to oscillate"
        return "the system leaves it, and no other stable steady state was found"

    def explain(self, event: _Event) -> str:
        place = event.place
        at = _shown(self.flow.value(place.s))
        stable = "stable" in (event.before.stability, event.after.stability)
        if event.kind == "fold":
            sign = 1 if max(event.before.s, event.after.s) <= place.s + 1e-12 else -1
            side = "Above" if sign > 0 else "Below"
            if not stable:
                return f"{side} {at} two unstable steady states vanish. This is hardly visible."
            return f"{side} {at} the steady state is lost: " + self.next_state(
                self.aside(place.s, sign), place
            )
        if event.kind == "hopf":
            turning = [v for v in place.eigenvalues if v.imag > 0]
            pair = min(turning, key=lambda v: abs(v.real))
            period = _shown(2 * math.pi / pair.imag)
            unit = self.flow.compiled.model.time.unit
            period += f" {unit}" if unit else ""
            if not stable:
                return (
                    f"At {at} an oscillation with a period near {period} begins or ends around a "
                    "steady state that is unstable anyway. This is hardly visible."
                )
            calm = event.before if event.before.stability == "stable" else event.after
            side = "Above" if calm.s < place.s else "Below"
            return (
                f"{side} {at} the steady state is no longer stable: swings around it grow, at "
                f"first with a period near {period}"
            )
        below, above = (self.near(place, sign) for sign in (-1, 1))
        if {len(below), len(above)} == {1, 3}:
            side, other = ("Above", "Below") if len(above) == 3 else ("Below", "Above")
            few, many = (below, above) if len(above) == 3 else (above, below)
            text = f"{side} {at} one steady state becomes three"
            if sum(p.stability == "stable" for p in many) == 2:
                return f"{text}: the middle one is unstable, and the system goes to one side"
            if few[0].stability != "stable":
                return f"{text}. {other} it the system moves away from all of them"
            return text
        if any(p.stability == "stable" for p in [*below, *above]):
            texts = [t for sign in (-1, 1) if (t := self.settles(place, sign))]
            return f"At {at} two steady states meet and change roles. {'. '.join(texts)}"
        return f"At {at} two unstable steady states meet. This is hardly visible."

    def settles(self, place: _Place, sign: int) -> str:
        """Where the system rests some way from a crossing, so that the difference shows."""
        s = self.aside(place.s, sign, 0.1)
        calm = [p for p in self.tracer.states(s) if p.stability == "stable"]
        if not calm:
            return ""
        nearest = _describe(self.flow, min(calm, key=lambda p: _distance(place.u, p.u)))
        side = "Above" if sign > 0 else "Below"
        return f"{side} it, such as at {_shown(self.flow.value(s))}, the system rests at {nearest}"

    def near(self, place: _Place, sign: int) -> list[_Place]:
        s = self.aside(place.s, sign)
        reach = 10 * math.sqrt(abs(s - place.s))
        return [p for p in self.tracer.states(s) if _distance(place.u, p.u) < reach]

    def coexistence(self) -> list[str]:
        """Ranges with several stable steady states, where history decides."""
        ranges: list[list[float]] = []
        for a, b in zip(self.marks, self.marks[1:], strict=False):
            if b - a < 1e-6:
                continue
            states = self.tracer.states((a + b) / 2)
            if sum(p.stability == "stable" for p in states) < 2:
                continue
            if ranges and abs(ranges[-1][1] - a) < 1e-6:
                ranges[-1][1] = b
            else:
                ranges.append([a, b])
        notes = [
            f"Between {_shown(self.flow.value(a))} and {_shown(self.flow.value(b))} there are "
            "several stable steady states: where the system settles depends on its history."
            for a, b in ranges
        ]
        beside = [
            o.s
            for o in self.orbits
            if any(p.stability == "stable" for p in self.tracer.states(o.s))
        ]
        if beside:
            first, last = (_shown(self.flow.value(s)) for s in (min(beside), max(beside)))
            where = f"At {first}" if first == last else f"Around {first} to {last}"
            notes.append(
                f"{where} an oscillation exists next to a stable steady state: which one is seen "
                "depends on the history."
            )
        return notes


# -- the study -----------------------------------------------------------------------------


def _check(
    compiled: CompiledModel, parameter: str, low: float, high: float, seconds: float
) -> None:
    issues = []
    if parameter not in compiled.constants:
        hint = " Give an element, such as name[north]." if parameter in compiled.dims_of else ""
        message = f"'{parameter}' is not a constant of this model.{hint}"
        issues.append(Issue("parameter", message))
    if not (math.isfinite(low) and math.isfinite(high)) or high <= low:
        issues.append(Issue("to", "the range needs two finite numbers, the first one smaller"))
    if not seconds > 0:
        issues.append(Issue("seconds", "must be positive"))
    if issues:
        raise ModelError(issues)


def _acts_on(compiled: CompiledModel, parameter: str) -> tuple[bool, bool]:
    """Whether a constant enters the net flows, and whether it enters the initial stocks."""
    nodes = compiled.nodes

    def reaches(pending: set[str]) -> bool:
        seen: set[str] = set()
        while pending:
            node_id = pending.pop()
            if node_id == parameter:
                return True
            if node_id in nodes and node_id not in seen:
                seen.add(node_id)
                node = nodes[node_id]
                # A value kept from the initial time depends on the start of what it reads.
                pending |= node.start_inputs() if node.kind == "initial" else node.inputs()
        return False

    stocks = [nodes[s] for s in compiled.ids("stock")]
    flows = {n for s in stocks if s.equation is not None for n in names(s.equation)}
    return reaches(flows), reaches({n for s in stocks for n in s.start_inputs()})


def tipping_points(
    compiled: CompiledModel,
    parameter: str,
    low: float,
    high: float,
    overrides: Mapping[str, float] | None = None,
    *,
    cycles: bool = True,
    seconds: float = 10,
) -> dict[str, Any]:
    """How steady states change while ``parameter`` goes from ``low`` to ``high``.

    Returns the ``Tipping`` of the API: branches of steady states with their stability, the points
    where the behaviour changes, and the size of oscillations. Steady states and stability are those
    of the continuous equations; a run with a long step can behave differently.
    """
    from scipy import optimize  # noqa: F401  # used by symbolic.py

    low, high = float(low), float(high)
    _check(compiled, parameter, low, high, seconds)
    others = {k: float(v) for k, v in (overrides or {}).items() if k != parameter}
    flow = _Flow(compiled, parameter, low, high, others)
    direct, initial = _acts_on(compiled, parameter)
    begin = clock.monotonic()  # the limit is for the search, not for loading libraries
    if not direct and not initial:
        message = f"'{parameter}' acts on no stock, so it cannot change a steady state"
        raise ModelError([Issue("parameter", message)])

    seeds, searched, families = _seeds(flow, begin + (0.4 if cycles else 0.5) * seconds)
    flow.find_laws()
    if not direct and not len(flow.laws):
        message = (
            f"'{parameter}' only sets where the stocks start. The steady states are the same for "
            "every value: choose a constant that acts on a flow"
        )
        raise ModelError([Issue("parameter", message)])

    tracer = _Tracer(flow, begin + (0.7 if cycles else 0.95) * seconds)
    for seed in seeds:
        tracer.add(seed)
    tracer.curves = [c for c in tracer.curves if len(c.places) > 1]

    orbits: list[_Orbit] = []
    settled = True
    if cycles:
        orbits, settled = _find_cycles(tracer, begin + 0.95 * seconds)
        flow.at = None

    writer = _Writer(tracer, orbits)
    points = _points(tracer, writer)
    branches = [_branch(flow, c) for c in sorted(tracer.curves, key=lambda c: c.places[0].s)]
    complete = searched and settled and not tracer.out_of_time

    notes = _summary(flow, tracer, writer, points, families)
    if orbits:
        notes.append(
            "Oscillations were simulated: their lowest and highest values are shown for "
            f"{len(orbits)} values of {parameter}."
        )
    if flow.unbounded:
        notes.append("Some swings grow without limit and are not shown.")
    if not settled:
        notes.append("Some oscillations did not settle within the time limit and are not shown.")
    if not searched or tracer.out_of_time:
        notes.append("The time limit stopped the search: steady states may be missing.")
    return {
        "parameter": parameter,
        "from": low,
        "to": high,
        "stocks": [s for s in flow.system.stocks if not s.startswith("#")],
        "branches": branches,
        "points": points,
        "cycles": _envelope(flow, orbits),
        "complete": complete,
        "message": " ".join(notes),
    }


def _branch(flow: _Flow, curve: _Curve) -> dict[str, Any]:
    rows = [flow.values(p.u) for p in curve.places]
    return {
        "parameter": [flow.value(p.s) for p in curve.places],
        "values": {name: [row[name] for row in rows] for name in rows[0]},
        "stability": [p.stability for p in curve.places],
    }


def _points(tracer: _Tracer, writer: _Writer) -> list[dict[str, Any]]:
    """Events of all curves by value of the constant; a crossing lies on two curves."""
    kept: list[_Event] = []
    events = [e for c in tracer.curves for e in c.events]
    crossings = [e.place.u for e in events if e.kind == "branch"]
    for event in sorted(events, key=lambda e: (e.place.s, e.kind)):
        if event.kind == "fold" and any(_distance(u, event.place.u) < 1e-4 for u in crossings):
            continue  # a curve of a pitchfork turns exactly where it crosses the other
        double = any(
            e.kind == event.kind and _distance(e.place.u, event.place.u) < 1e-4 for e in kept
        )
        if not double:
            kept.append(event)
    flow = tracer.flow
    return [
        {
            "kind": e.kind,
            "parameter": flow.value(e.place.s),
            "values": flow.values(e.place.u),
            "message": writer.explain(e).rstrip(".") + ".",
        }
        for e in kept
    ]


def _envelope(flow: _Flow, orbits: Sequence[_Orbit]) -> dict[str, Any] | None:
    if not orbits:
        return None
    shown = [(i, s) for i, s in enumerate(flow.system.stocks) if not s.startswith("#")]

    def column(pick: Callable[[_Orbit], np.ndarray], index: int) -> list[float]:
        return [float(pick(o)[index] * flow.scale[index]) for o in orbits]

    return {
        "parameter": [flow.value(o.s) for o in orbits],
        "low": {s: column(lambda o: o.low, i) for i, s in shown},
        "high": {s: column(lambda o: o.high, i) for i, s in shown},
    }


def _summary(
    flow: _Flow,
    tracer: _Tracer,
    writer: _Writer,
    points: Sequence[dict[str, Any]],
    families: bool,
) -> list[str]:
    name, low, high = flow.parameter, _shown(flow.low), _shown(flow.high)
    notes = []
    if families:
        notes.append(
            "Some steady states are not isolated: neighbouring states are at rest too. Those were "
            "not followed."
        )
    if not tracer.curves:
        if not families:
            notes.append(
                f"No steady state was found for {name} from {low} to {high}. Some stocks may grow "
                "or shrink forever."
            )
        return notes
    if not points:
        notes.append(
            f"No tipping point: from {low} to {high} the steady states only change gradually."
        )
    else:
        count = len(points)
        notes.append(
            f"The behaviour changes at {count} value{'s' if count > 1 else ''} of {name} from "
            f"{low} to {high}."
        )
    kinds = {p.stability for c in tracer.curves for p in c.places}
    if "stable" not in kinds and (points or "neutral" not in kinds):
        notes.append("No steady state in this range is stable.")
    notes += writer.coexistence()
    if len(flow.laws):
        total = "A total never changes" if len(flow.laws) == 1 else "Some totals never change"
        notes.append(f"{total}: it keeps the value of the initial state.".replace(
            "totals never change: it keeps the value", "totals never change: they keep the values"
        ))  # fmt: skip
    if tracer.lost:
        where = ", ".join(sorted({_shown(flow.value(s)) for s in tracer.lost}))
        notes.append(
            f"At {name} = {where} a steady state could not be followed further: an equation jumps "
            "there or leaves its domain."
        )
    if tracer.far:
        notes.append("Some steady states move away without limit.")
    if any(v < 0 for c in tracer.curves for p in c.places for v in flow.values(p.u).values()):
        notes.append("Steady states with negative stocks solve the equations but may mean nothing.")
    return notes


__all__ = ["tipping_points"]
