"""The time loop, compiled once by Numba and shared by all models.

The compiled code is kept on disk (``NUMBA_CACHE_DIR``), so only the first use on a machine waits
for the compiler. The rules within a step are those of :func:`stockflow.simulate._integrate`.
Functions have no type hints because Numba finds the types itself.
"""

from __future__ import annotations

from functools import partial
from typing import Any

import numpy as np
from numba import njit

from .integrate import DP_A, DP_C, DP_E, GAMMA, SDIRK_A, SDIRK_C, SDIRK_E, SETTINGS

METHODS = {"euler": 0, "heun": 1, "rk4": 2, "rk45": 3, "stiff": 4}
OK, FAULT, TOO_MANY_STEPS = 0, 1, 2
_A, _C, _E = DP_A, DP_C, DP_E
_SA, _SC, _SE = SDIRK_A, SDIRK_C, SDIRK_E
_RTOL, _ATOL, _MAX_INNER = SETTINGS
_MAX_FULL = 3000  # stocks; a full matrix of this size needs 72 MB


# For small functions that only compiled code calls: without code for calls from Python, and without
# reference counts, which took longer than the work. They cannot create arrays.
_small: Any = partial(
    njit,
    cache=True,
    nogil=True,
    _nrt=False,
    no_cpython_wrapper=True,
    no_cfunc_wrapper=True,
)


@_small()
def _copy(to, values, n):
    # Assigning to a slice would do the same, but takes seconds to compile.
    for i in range(n):
        to[i] = values[i]


@_small()
def _fill(to, value, n):
    for i in range(n):
        to[i] = value


@_small()
def _all_finite(values, n):
    fine = True
    for i in range(n):
        fine &= abs(values[i]) < np.inf
    return fine


@_small()
def _derivative(rhs, c, t, th, y, h, v, d, x, f):
    rhs(c.ctypes, t, th, y.ctypes, h.ctypes, v.ctypes, d.ctypes, x.ctypes, f.ctypes)


@_small()
def _error(change, a, b):
    """Largest error relative to the tolerance. A failed run gives 0, so that it ends."""
    worst = 0.0
    for i in range(len(a)):
        ratio = abs(change[i]) / (_ATOL + _RTOL * max(abs(a[i]), abs(b[i])))
        if np.isfinite(ratio) and ratio > worst:
            worst = ratio
    return worst


@_small()
def _factorize(m, pivots):
    n = len(m)
    for k in range(n):
        p = k
        for i in range(k + 1, n):
            if abs(m[i, k]) > abs(m[p, k]):
                p = i
        pivots[k] = p
        if p != k:
            for j in range(n):
                m[k, j], m[p, j] = m[p, j], m[k, j]
        if m[k, k] == 0.0:
            m[k, k] = 1e-300
        for i in range(k + 1, n):
            if m[i, k] != 0.0:
                factor = m[i, k] / m[k, k]
                m[i, k] = factor
                for j in range(k + 1, n):
                    m[i, j] -= factor * m[k, j]


@_small()
def _solve(m, pivots, b):
    n = len(m)
    for k in range(n):  # rows were exchanged as a whole, factors included
        p = pivots[k]
        if p != k:
            b[k], b[p] = b[p], b[k]
    for i in range(n):
        total = b[i]
        for j in range(i):
            total -= m[i, j] * b[j]
        b[i] = total
    for i in range(n - 1, -1, -1):
        total = b[i]
        for j in range(i + 1, n):
            total -= m[i, j] * b[j]
        b[i] = total / m[i, i]


@_small()
def _factorize_sparse(m, order, pointers, columns, diagonal, row):
    """Factorise within the pattern, without exchanging rows. ``row`` is work space."""
    for i in range(len(order)):
        for p in range(pointers[i], pointers[i + 1]):
            row[columns[p]] = m[p]
        for p in range(pointers[i], diagonal[i]):
            k = columns[p]
            pivot = m[diagonal[k]]
            factor = row[k] / (pivot if pivot != 0.0 else 1e-300)
            row[k] = factor
            if factor != 0.0:
                for j in range(diagonal[k] + 1, pointers[k + 1]):
                    row[columns[j]] -= factor * m[j]
        for p in range(pointers[i], pointers[i + 1]):
            m[p] = row[columns[p]]


@_small()
def _solve_sparse(m, order, pointers, columns, diagonal, b, x):
    n = len(order)
    for i in range(n):
        total = b[order[i]]
        for p in range(pointers[i], diagonal[i]):
            total -= m[p] * x[columns[p]]
        x[i] = total
    for i in range(n - 1, -1, -1):
        total = x[i]
        for p in range(diagonal[i] + 1, pointers[i + 1]):
            total -= m[p] * x[columns[p]]
        pivot = m[diagonal[i]]
        x[i] = total / (pivot if pivot != 0.0 else 1e-300)
    for i in range(n):
        b[order[i]] = x[i]


@njit(cache=True, nogil=True)
def _accurate(scale, jac, column_ends, entry_rows, m, order, pointers, columns, diagonal):
    """Test the factors on one system, because no row exchange protects them from small pivots."""
    n = len(order)
    b, x = np.empty(n), np.empty(n)
    for i in range(n):
        b[i] = 1.0 + (i % 7) * 0.25
    sizes, rest = np.empty(n), np.empty(n)
    _copy(sizes, b, n)
    _copy(rest, b, n)
    _solve_sparse(m, order, pointers, columns, diagonal, b, x)
    for j in range(n):
        rest[j] -= b[j]
        sizes[j] += abs(b[j])
        for e in range(column_ends[j], column_ends[j + 1]):
            part = scale * jac[e] * b[j]
            rest[entry_rows[e]] += part
            sizes[entry_rows[e]] += abs(part)
    fine = True
    for i in range(n):
        fine &= abs(rest[i]) <= 1e-9 * sizes[i]
    return fine


@njit(cache=True, nogil=True)
def _stiff(rhs, c, t, th, y, h, v, x, f, dt, size, k, pattern, w):
    """See :class:`stockflow.integrate.Stiff`, and :mod:`stockflow.sparse` for ``pattern``."""
    group_ends, members, column_ends, entry_rows = pattern[0], pattern[1], pattern[2], pattern[3]
    targets, order, pointers, columns, diagonal = (
        pattern[4], pattern[5], pattern[6], pattern[7], pattern[8],
    )  # fmt: skip
    n = len(y)
    done, fresh, factored, full = 0.0, False, -1.0, True
    z, base, point, r = w[0], w[1], w[2], w[3]
    if not _all_finite(y, n):  # a failed run in a batch
        return OK
    sparse = len(order) > 0
    jac, m, work, deltas = np.empty(len(entry_rows)), np.empty(len(columns)), np.empty(n), z
    side = 0 if sparse else n
    lu, pivots = np.empty((side, side)), np.empty(n, np.int64)
    for _ in range(_MAX_INNER):
        step = min(size[0], dt - done)
        if step <= dt * 1e-12:  # not the end of the step, which is found below
            return TOO_MANY_STEPS
        now = t + done
        if not fresh:
            _derivative(rhs, c, now, th, y, h, v, base, x, f)
            for group in range(len(group_ends) - 1):
                chosen = members[group_ends[group] : group_ends[group + 1]]
                for j in chosen:
                    work[j] = y[j]
                    y[j] += 1.5e-8 * max(abs(y[j]), 1e-5)
                    deltas[j] = y[j] - work[j]
                _derivative(rhs, c, now, th, y, h, v, r, x, f)
                for j in chosen:
                    y[j] = work[j]
                    for e in range(column_ends[j], column_ends[j + 1]):
                        i = entry_rows[e]
                        jac[e] = (r[i] - base[i]) / deltas[j]
            fresh, factored = True, -1.0
        if factored != step:
            full = not sparse
            if sparse:
                _fill(m, 0.0, len(m))
                for e in range(len(jac)):
                    m[targets[e]] = -step * GAMMA * jac[e]
                for i in range(n):
                    m[diagonal[i]] += 1.0
                _factorize_sparse(m, order, pointers, columns, diagonal, work)
                full = not _accurate(
                    step * GAMMA, jac, column_ends, entry_rows,
                    m, order, pointers, columns, diagonal,
                )  # fmt: skip
                if full and n > _MAX_FULL:  # a shorter step makes the diagonal dominant
                    size[0] = step * 0.25
                    continue
                if full and len(lu) == 0:
                    lu = np.empty((n, n))
            if full:
                for j in range(n):
                    _fill(lu[j], 0.0, n)
                for j in range(n):
                    for e in range(column_ends[j], column_ends[j + 1]):
                        lu[entry_rows[e], j] = -step * GAMMA * jac[e]
                    lu[j, j] += 1.0
                _factorize(lu, pivots)
            factored = step
        converged, slow = True, False
        before = f[0]
        for s in range(5):
            for i in range(n):
                total = 0.0
                for j in range(s):
                    total += _SA[s, j] * k[j, i]
                base[i] = y[i] + step * total
                z[i] = step * GAMMA * k[s - 1, i] if s else 0.0
            converged = False
            for turn in range(8):
                for i in range(n):
                    point[i] = base[i] + z[i]
                _derivative(rhs, c, now + _SC[s] * step, th, point, h, v, k[s], x, f)
                for i in range(n):
                    r[i] = step * GAMMA * k[s, i] - z[i]
                if full:
                    _solve(lu, pivots, r)
                else:
                    _solve_sparse(m, order, pointers, columns, diagonal, r, work)
                for i in range(n):
                    z[i] += r[i]
                if not _all_finite(r, n):
                    break
                if _error(r, y, point) < 1e-3:
                    converged = True
                    slow = slow or turn > 3
                    break
            if not converged:
                break
            for i in range(n):
                k[s, i] = z[i] / (step * GAMMA)
                point[i] = base[i] + z[i]
        if not converged:
            f[0] = before  # an error at a trial value is no error of the model
            size[0] = step * 0.25
            fresh = False
            continue
        for i in range(n):
            total = 0.0
            for s in range(5):
                total += _SE[s] * k[s, i]
            r[i] = step * total
        if full:
            _solve(lu, pivots, r)
        else:
            _solve_sparse(m, order, pointers, columns, diagonal, r, work)
        error = _error(r, y, point)
        grow = min(5.0, max(0.2, 0.9 * error**-0.25)) if error > 0 else 5.0
        if error <= 1:
            done += step
            for i in range(n):
                y[i] = point[i]
            size[0] = max(size[0], step * grow) if grow > 1.2 else min(size[0], step)
            if slow or grow < 1.0:
                fresh = False
                size[0] = step * grow
            if done >= dt * (1 - 1e-12):
                return OK
        else:
            size[0] = step * grow
    return TOO_MANY_STEPS


@njit(cache=True, nogil=True)
def _adaptive(rhs, c, t, th, y, h, v, x, f, dt, size, k, w):
    """See :class:`stockflow.integrate.DormandPrince`."""
    n = len(y)
    done = 0.0
    point, change = w[0], w[1]
    if not _all_finite(y, n):
        return OK  # the run failed before
    for _ in range(_MAX_INNER):
        step = min(size[0], dt - done)
        if step <= dt * 1e-12:  # not the end of the step, which is found below
            return TOO_MANY_STEPS
        before = f[0]
        for s in range(7):
            for i in range(n):
                total = 0.0
                for j in range(s):
                    total += _A[s, j] * k[j, i]
                point[i] = y[i] + step * total
            _derivative(rhs, c, t + done + _C[s] * step, th, point, h, v, k[s], x, f)
            if s == 0:
                before = f[0]  # an error at accepted values is one of the model
        for i in range(n):
            total = 0.0
            for s in range(7):
                total += _E[s] * k[s, i]
            change[i] = step * total
        if f[0] != before or not _all_finite(change, n) or not _all_finite(point, n):
            f[0] = before  # an error at a trial value is no error of the model
            size[0] = step * 0.25
            continue
        error = _error(change, y, point)
        if error <= 1:
            done += step
            for i in range(n):
                y[i] = point[i]
        grow = min(5.0, max(0.2, 0.9 * error**-0.2)) if error > 0 else 5.0
        size[0] = step * grow if error > 1 else max(size[0], step * grow)
        if done >= dt * (1 - 1e-12):
            return OK
    return TOO_MANY_STEPS


@_small(forceinline=True)
def _explicit(rhs, method, c, t, th, y, h, v, x, f, dt, k, w):
    """One step of a method without error control."""
    ns = len(y)
    if method == 0:
        _derivative(rhs, c, t, th, y, h, v, k[0], x, f)
        for i in range(ns):
            y[i] += dt * k[0, i]
    elif method == 1:
        _derivative(rhs, c, t, th, y, h, v, k[0], x, f)
        for i in range(ns):
            w[0, i] = y[i] + dt * k[0, i]
        _derivative(rhs, c, t + dt, th, w[0], h, v, k[1], x, f)
        for i in range(ns):
            y[i] += 0.5 * dt * (k[0, i] + k[1, i])
    elif method == 2:
        half = 0.5 * dt
        _derivative(rhs, c, t, th, y, h, v, k[0], x, f)
        for i in range(ns):
            w[0, i] = y[i] + half * k[0, i]
        _derivative(rhs, c, t + half, th, w[0], h, v, k[1], x, f)
        for i in range(ns):
            w[0, i] = y[i] + half * k[1, i]
        _derivative(rhs, c, t + half, th, w[0], h, v, k[2], x, f)
        for i in range(ns):
            w[0, i] = y[i] + dt * k[2, i]
        _derivative(rhs, c, t + dt, th, w[0], h, v, k[3], x, f)
        for i in range(ns):
            y[i] += dt / 6 * (k[0, i] + 2 * (k[1, i] + k[2, i]) + k[3, i])


@njit(cache=True, nogil=True)
def _controlled(rhs, method, c, t, th, y, h, v, x, f, dt, size, k, w, pattern):
    """One step of a method that chooses its inner steps. Returns a code."""
    if len(y) == 0:
        return OK
    if method == 3:
        return _adaptive(rhs, c, t, th, y, h, v, x, f, dt, size, k, w)
    return _stiff(rhs, c, t, th, y, h, v, x, f, dt, size, k, pattern, w)


@_small()
def _remember(y, d, x, root, shocked, floors, lags, first, offsets, history, n):
    """Disturb and limit the stocks after step ``n``, and move delays and samples on.

    ``x`` holds the inputs of delays and samples, followed by the disturbances.
    """
    nd = len(d)
    for i in range(len(shocked)):
        y[shocked[i]] += root * x[nd + i]
    for i in floors:
        if y[i] < 0.0:
            y[i] = 0.0
    for i in range(nd):
        lag = lags[i]
        if lag < 0:
            d[i] = x[i]
            continue
        history[offsets[i] + n % lag] = x[i]
        oldest = history[offsets[i] + (n + 1) % lag]
        d[i] = oldest if n + 1 >= lag else first[i]


@njit(cache=True, nogil=True)
def advance(
    rhs,
    observe,
    method,
    clock,
    C,
    Y,
    D,
    first,
    size,
    lags,
    offsets,
    history,
    noise,
    floors,
    shocked,
    places,
    out,
    strict,
    runs,
    pattern,
):
    """Move the runs ``runs[0] <= r < runs[1]`` from step ``clock[0]`` to ``clock[1]``.

    Y, D, size and history hold the state of each run and are updated. Saved values go to
    ``out[row, place, run]``. Noise for fewer runs is used again by the others. With ``strict`` the
    loop ends at the first fault. Returns the code and the step at which it stopped.
    """
    begin, end, last, every = clock[0], clock[1], clock[2], clock[3]
    ns, nd, nn = Y.shape[1], D.shape[1], noise.shape[1]
    y = np.empty(ns)
    h = np.empty(nn + nd)
    v = np.empty(len(places[0]))
    x = np.empty(nd + len(shocked) + 1)
    k = np.empty((7, ns))
    w = np.empty((4, ns))
    fault = np.zeros(1, dtype=np.int64)
    chosen = places[1]
    watch = nd > 0 or len(shocked) > 0
    memory = watch or len(floors) > 0
    for run in range(runs[0], runs[1]):
        c = C[run]
        t0, dt = c[-3], c[-1]
        root = np.sqrt(dt)
        _copy(y, Y[run], ns)
        d, lag, begun, past = D[run], lags[run], first[run], history[run]
        for n in range(begin, end + 1):
            if n == end and end != last:
                break
            t = t0 + n * dt
            th = t + 0.5 * dt
            for i in range(nn):
                h[i] = noise[n - begin, i, run % noise.shape[2]]
            for i in range(nd):
                h[nn + i] = d[i]
            save = n % every == 0
            if save or watch:
                _derivative(observe, c, t, th, y, h, v, k[0], x, fault)
                if save:
                    row = n // every
                    for i in range(len(chosen)):
                        out[row, i, run] = v[chosen[i]]
            if strict and fault[0]:
                return FAULT, n
            if n == last:
                break
            if method < 3:
                _explicit(rhs, method, c, t, th, y, h, v, x, fault, dt, k, w)
            else:
                inner = size[run]
                code = _controlled(
                    rhs, method, c, t, th, y, h, v, x, fault, dt, inner, k, w, pattern
                )
                if code != OK:
                    if strict:
                        return code, n
                    _fill(y, np.nan, ns)
                    inner[0] = np.inf
            if memory:
                _remember(y, d, x, root, shocked, floors, lag, begun, offsets, past, n)
        _copy(Y[run], y, ns)
    return OK, end
