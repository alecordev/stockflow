"""The time loop of models with agents or processes, compiled once by Numba.

This is :mod:`stockflow.hybrid` for machine code: the same steps in the same order, with the same
random numbers. Change both together. What a group consists of comes as arrays of integers from
:class:`stockflow.hybrid_native.GroupCode`. A loop that meets an impossible value stops with a code;
the Python version then repeats the run and explains the problem.
"""

# mypy: disable-error-code="no-untyped-def, untyped-decorator"

from __future__ import annotations

import numpy as np
from numba import njit

from .hybrid import MAX_ARRIVALS, MAX_EVENTS_AT_ONCE, TOLERANCE
from .kernels import (
    OK,
    _all_finite,
    _controlled,
    _copy,
    _derivative,
    _explicit,
    _fill,
    _remember,
    _small,
)

FAULT, REPEAT, STOPPED = 1, 3, 4
_BLOCK = 1024  # random values of one expression drawn at once
_INF = np.inf
# Numba compiles a function once more for a literal number than for a variable.
_NONE, _ONE = np.int64(0), np.int64(1)


@_small(error_model="numpy")
def _compute(formula, table, lists, g, which, c, t, dt, m, a, rows, n, z, out):
    """Fill ``out`` for ``n`` agents. Returns how many different values there are (n or 1)."""
    each, draws, first = table[which, 0], table[which, 1], table[which, 2]
    size = n if each else 1
    for r in range(draws):
        kind = lists[first + r]
        if kind == 0:
            for i in range(size):
                z[r, i] = g.random()
        elif kind == 1:
            for i in range(size):
                z[r, i] = g.standard_normal()
        else:
            for i in range(size):
                z[r, i] = g.standard_exponential()
    formula(
        which, c.ctypes, t, t + 0.5 * dt, m.ctypes, a.ctypes, a.shape[1],
        rows.ctypes, size, z.ctypes, z.shape[1], out.ctypes,
    )  # fmt: skip
    if not each:
        for i in range(1, n):
            out[i] = out[0]
    return size


@_small()
def _positive(values, n):
    fine = True
    for i in range(n):
        fine &= 0 <= values[i] < _INF
    return fine


@_small()
def _small_sum(a, low, n):
    if n < 8:
        total = -0.0
        for i in range(low, low + n):
            total += a[i]
        return total
    r0, r1, r2, r3 = a[low], a[low + 1], a[low + 2], a[low + 3]
    r4, r5, r6, r7 = a[low + 4], a[low + 5], a[low + 6], a[low + 7]
    whole = n - n % 8
    for i in range(low + 8, low + whole, 8):
        r0 += a[i]
        r1 += a[i + 1]
        r2 += a[i + 2]
        r3 += a[i + 3]
        r4 += a[i + 4]
        r5 += a[i + 5]
        r6 += a[i + 6]
        r7 += a[i + 7]
    total = ((r0 + r1) + (r2 + r3)) + ((r4 + r5) + (r6 + r7))
    for i in range(low + whole, low + n):
        total += a[i]
    return total


@njit(cache=True, nogil=True)
def pairwise_sum(a, n):
    """The sum of the first ``n`` numbers, rounded as by NumPy."""
    # Parts still to be added, and sums waiting for the second half of their part.
    lows, sizes, done = np.empty(64, np.int64), np.empty(64, np.int64), np.empty(64, np.bool_)
    sums = np.empty(64)
    lows[0], sizes[0], done[0] = 0, n, False
    top, waiting = 1, 0
    while top:
        top -= 1
        low, size = lows[top], sizes[top]
        if done[top]:
            waiting -= 1
            sums[waiting - 1] += sums[waiting]
        elif size <= 128:
            sums[waiting] = _small_sum(a, low, size)
            waiting += 1
        else:
            half = size // 2
            half -= half % 8
            done[top] = True
            lows[top + 1], sizes[top + 1], done[top + 1] = low + half, size - half, False
            lows[top + 2], sizes[top + 2], done[top + 2] = low, half, False
            top += 3
    return sums[0] + 0.0


@njit(cache=True, nogil=True)
def _wider(a, wide):
    b = np.empty((a.shape[0], wide), a.dtype)
    for i in range(len(a)):
        _copy(b[i], a[i], a.shape[1])
    return b


# -- agents --------------------------------------------------------------------------------


@_small(error_model="numpy")
def _first_event(g, hazard, n, out):
    for i in range(n):
        moment = g.standard_exponential() / hazard[i]
        out[i] = _INF if np.isnan(moment) else moment


@_small()
def _keep(a, state, low, n, gone, limit, limits):
    """Remove the agents from ``low`` on that leave before the limit. Returns how many remain."""
    kept = low
    for i in range(low, n):
        if gone[i - low] > (limits[i - low] if limit < 0 else limit):
            if kept != i:
                for j in range(a.shape[0]):
                    a[j, kept] = a[j, i]
                state[kept] = state[i]
            kept += 1
    return kept


@njit(cache=True, nogil=True, error_model="numpy")
def _step_agents(formula, table, lists, spec, p, g, c, m, t, dt, a, b, w, z, ints, q, links, flows):
    """Move a population over one step; see ``_Agents.advance``.

    a: columns of agents. b: new attributes. w, z: work space. ints: state, all rows in order, rows
    in the state considered, choice, movers, their target, movers of one transition. q: number of
    agents, agents that ever entered. links: pointers and ends of the network.
    """
    na, ns = spec[p + 2], spec[p + 3]
    leaves = spec[p + 10] >= 0
    n = q[0]
    inside, around, since = na + 3, na + 3 + ns, na + 3 + 2 * ns
    state, every, rows, choice = ints[0], ints[1], ints[2], ints[3]
    moved, target, some = ints[4], ints[5], ints[6]
    at, gone, total, value = w[0], w[1], w[2], w[3]
    if spec[p + 7]:
        scale = 10.0 ** max(0, 9 - int(np.floor(np.log10(dt))))
        for i in range(n):
            a[na + 1, i] = np.rint((t - a[since, i]) * scale) / scale

    mutable = p + spec[p + 21]
    for j in range(spec[p + 22]):
        k = spec[mutable + j]
        _copy(b[k], a[k], n)
    changes = p + spec[p + 11]
    for j in range(spec[p + 12]):
        k, is_rate, which = spec[changes + 3 * j : changes + 3 * j + 3]
        _compute(formula, table, lists, g, which, c, t, dt, m, a, every, n, z, value)
        if is_rate:
            for i in range(n):
                b[k, i] = a[k, i] + value[i] * dt
        else:
            _copy(b[k], value, n)
        if not _all_finite(b[k], n):
            return FAULT
    if leaves:
        which = spec[p + 10]
        size = _compute(formula, table, lists, g, which, c, t, dt, m, a, every, n, z, value)
        if not _positive(value, size):
            return FAULT
        _first_event(g, value, n, gone)

    movers = 0
    moves, sources = p + spec[p + 19], p + spec[p + 13]
    for number in range(spec[p + 14]):
        source = spec[sources + 9 * number : sources + 9 * number + 9]
        count = 0
        for i in range(n):
            rows[count] = i
            count += state[i] == source[0]
        if not count:
            continue
        _fill(at, _INF, count)
        _fill(choice, -1, count)
        rates = p + source[1]
        if source[2]:
            for j in range(source[2]):
                which = spec[moves + 8 * spec[rates + j] + 3]
                hazard = w[4 + j]
                _compute(formula, table, lists, g, which, c, t, dt, m, a, rows, count, z, hazard)
                if not _positive(hazard, count):
                    return FAULT
                for i in range(count):
                    total[i] = hazard[i] if j == 0 else total[i] + hazard[i]
            _first_event(g, total, count, at)
            _fill(choice, spec[rates], count)
            if source[2] > 1:
                for i in range(count):
                    draw = g.random() * total[i]
                    reached = 0.0
                    for j in range(source[2] - 1):
                        reached += w[4 + j, i]
                        if draw >= reached:
                            choice[i] = spec[rates + j + 1]
        for j in range(source[4]):
            k = spec[p + source[3] + j]
            due = a[spec[moves + 8 * k + 7]]
            new = 0
            for i in range(count):
                some[new] = rows[i]
                new += np.isnan(due[rows[i]])
            if new:
                which = spec[moves + 8 * k + 3]
                _compute(formula, table, lists, g, which, c, t, dt, m, a, some, new, z, value)
                if not _positive(value, new):
                    return FAULT
                for i in range(new):
                    due[some[i]] = value[i]
            for i in range(count):
                left = due[rows[i]] + a[since, rows[i]] - t
                if left < at[i]:
                    at[i], choice[i] = left, k
        for j in range(source[6]):
            k = spec[p + source[5] + j]
            which = spec[moves + 8 * k + 3]
            _compute(formula, table, lists, g, which, c, t, dt, m, a, rows, count, z, value)
            if not _all_finite(value, count):
                return FAULT
            for i in range(count):
                if value[i] != 0:
                    at[i], choice[i] = 0.0, k
        for i in range(count):
            if not (at[i] <= dt * (1 + TOLERANCE)) or (leaves and not (at[i] <= gone[rows[i]])):
                choice[i] = -1
        for j in range(source[8]):
            k = spec[p + source[7] + j]
            move = spec[moves + 8 * k : moves + 8 * k + 8]
            begin = movers
            size = 0
            for i in range(count):
                if choice[i] == k:
                    row = rows[i]
                    some[size] = row
                    size += 1
                    moved[movers], target[movers] = row, move[2]
                    movers += 1
                    a[since, row] = t + (dt if move[0] == 1 else at[i])
            if not size:
                continue
            flows[move[4]] += size / dt
            # `since` was changed already, but `time_in_state` was computed before.
            for s in range(move[6]):
                name, which = spec[p + move[5] + 2 * s], spec[p + move[5] + 2 * s + 1]
                _compute(formula, table, lists, g, which, c, t, dt, m, a, some, size, z, value)
                if not _all_finite(value, size):
                    return FAULT
                for i in range(size):
                    b[name, some[i]] = value[i]
            for s in range(spec[p + 20]):
                if spec[moves + 8 * s + 7] >= 0 and spec[moves + 8 * s + 1] == move[2]:
                    due = a[spec[moves + 8 * s + 7]]
                    for i in range(begin, movers):
                        due[moved[i]] = np.nan

    for j in range(spec[p + 22]):
        k = spec[mutable + j]
        _copy(a[k], b[k], n)
    pointers, ends = links
    for i in range(movers):
        row, old, new = moved[i], state[moved[i]], target[i]
        state[row] = new
        a[inside + old, row] = 0.0
        a[inside + new, row] = 1.0
        if spec[p + 8]:
            for e in range(pointers[row], pointers[row + 1]):
                a[around + old, ends[e]] -= 1.0
                a[around + new, ends[e]] += 1.0
    if leaves:
        q[0] = _keep(a, state, _NONE, n, gone, dt, gone)
    return OK


@njit(cache=True, nogil=True, error_model="numpy")
def _arrive(formula, table, lists, spec, p, g, c, m, t, dt, a, b, w, z, ints, q):
    """Add the agents that arrive during the step. Returns a code and the arrays, now larger."""
    na, ns, stays, most = spec[p + 2], spec[p + 3], spec[p + 4], spec[p + 6]
    inside, since = na + 3, na + 3 + 2 * ns
    value = w[3]
    _compute(formula, table, lists, g, spec[p + 9], c, t, dt, m, a, ints[1], _ONE, z, value)
    if not _positive(value, _ONE):
        return FAULT, a, b, w, z, ints
    expected = value[0] * dt
    if expected > MAX_ARRIVALS:
        return FAULT, a, b, w, z, ints
    count = g.poisson(expected)
    if not count:
        return OK, a, b, w, z, ints
    old = q[0]
    n = old + count
    if n > 2 * most + 1000:  # nearly always an error, but they might leave at once
        return REPEAT, a, b, w, z, ints
    if n > a.shape[1]:
        wide = min(max(n, a.shape[1] * 3 // 2), 2 * most + 1000)
        a, b, ints = _wider(a, wide), _wider(b, wide), _wider(ints, wide)
        w, z = np.empty((w.shape[0], wide)), np.empty((z.shape[0], wide))
        _number(ints[1])
    state, new, value = ints[0], ints[1, old:], w[3]

    moments = a[since, old:n]
    for i in range(count):
        moments[i] = g.random()
    moments.sort()
    for i in range(count):
        moments[i] = t + moments[i] * dt
        a[na, old + i] = q[1] + i
    q[1] += count
    if spec[p + 7]:
        scale = 10.0 ** max(0, 9 - int(np.floor(np.log10(dt))))
        for i in range(old, n):
            a[na + 1, i] = np.rint((t - a[since, i]) * scale) / scale
    for j in range(ns):
        _fill(a[inside + j, old:], 0.0, count)
    for j in range(stays):
        _fill(a[since + 1 + j, old:], np.nan, count)
    _fill(state[old:], 0, count)
    if spec[p + 16]:
        shares, number = p + spec[p + 15], spec[p + 16]
        total, reached, place = w[2], w[1], ints[3]
        kept = np.empty((number, count))
        _fill(total, 0.0, count)
        for j in range(number):
            which = spec[shares + 2 * j + 1]
            _compute(formula, table, lists, g, which, c, t, dt, m, a, new, count, z, value)
            if not _positive(value, count):
                return FAULT, a, b, w, z, ints
            _copy(kept[j], value, count)
            for i in range(count):
                total[i] += value[i]
        for i in range(count):
            if not abs(total[i] - 1) < 1e-6:
                return FAULT, a, b, w, z, ints
        if number > 1:
            for i in range(count):
                draw = g.random() * total[i]
                reached[i], place[i] = 0.0, 0
                for j in range(number - 1):
                    reached[i] += kept[j, i]
                    place[i] += draw >= reached[i]
        else:
            _fill(place, 0, count)
        for i in range(count):
            state[old + i] = spec[shares + 2 * place[i]]
    if ns:
        for i in range(old, n):
            a[inside + state[i], i] = 1.0
    initial = p + spec[p + 17]
    for j in range(spec[p + 18]):
        k, which = spec[initial + 2 * j], spec[initial + 2 * j + 1]
        _compute(formula, table, lists, g, which, c, t, dt, m, a, new, count, z, value)
        if not _all_finite(value, count):
            return FAULT, a, b, w, z, ints
        _copy(a[k, old:], value, count)
    if spec[p + 10] >= 0:
        _compute(formula, table, lists, g, spec[p + 10], c, t, dt, m, a, new, count, z, value)
        if not _positive(value, count):
            return FAULT, a, b, w, z, ints
        _first_event(g, value, count, w[1])
        for i in range(count):
            w[2, i] = (t + dt) - a[since, old + i]
        n = _keep(a, state, old, n, w[1], -1.0, w[2])
    q[0] = n
    return (FAULT if n > most else OK), a, b, w, z, ints


@njit(cache=True, nogil=True, error_model="numpy")
def _report_agents(spec, p, a, state, q, flows, out):
    na, ns, n = spec[p + 2], spec[p + 3], q[0]
    out[0] = n
    _fill(out[1:], 0.0, ns)
    if ns:
        for i in range(n):
            out[1 + state[i]] += 1.0
    for k in range(na):
        total = pairwise_sum(a[k], n)
        out[1 + ns + 2 * k] = total / n if n else 0.0
        out[2 + ns + 2 * k] = total
    first = 1 + ns + 2 * na
    for i in range(spec[p + 5]):
        out[first + i] = flows[i]
    return first + spec[p + 5]


# -- processes -----------------------------------------------------------------------------
# A customer is a column of `x` and `ints` and has at most one event, the end of service or of
# patience, so memory grows with the number of customers in the system and with nothing else.
# x: moment of arrival, start of the wait, moment of the event.
# ints: stage, kind of event (0 service, 1 patience), order of the event, place in the heap,
# neighbours in the line, and the heap itself: customers sorted by event.

_ARRIVED, _SINCE, _MOMENT = 0, 1, 2
_STAGE, _KIND, _ORDER, _PLACE, _BEFORE, _AFTER, _HEAP = range(7)
# q: numbers of a process, followed by blocks for stages and resources.
_CAME, _LEFT, _GAVE_UP, _INSIDE, _EVENTS, _SCHEDULED, _FREE, _WRONG = range(8)
_COUNTS = 8


@_small()
def _sooner(x, ints, i, j):
    if x[_MOMENT, i] != x[_MOMENT, j]:
        return x[_MOMENT, i] < x[_MOMENT, j]
    if ints[_KIND, i] != ints[_KIND, j]:
        return ints[_KIND, i] < ints[_KIND, j]
    return ints[_ORDER, i] < ints[_ORDER, j]


@_small()
def _settle(x, ints, size, place):
    """Move the event at ``place`` of the heap to where it belongs."""
    heap, where = ints[_HEAP], ints[_PLACE]
    item = heap[place]
    while place > 0:
        parent = (place - 1) // 2
        if not _sooner(x, ints, item, heap[parent]):
            break
        heap[place] = heap[parent]
        where[heap[place]] = place
        place = parent
    while True:
        child = 2 * place + 1
        if child >= size:
            break
        if child + 1 < size and _sooner(x, ints, heap[child + 1], heap[child]):
            child += 1
        if not _sooner(x, ints, heap[child], item):
            break
        heap[place] = heap[child]
        where[heap[place]] = place
        place = child
    heap[place] = item
    where[item] = place


@_small()
def _schedule(x, ints, q, i, moment, kind):
    q[_SCHEDULED] += 1
    x[_MOMENT, i], ints[_KIND, i], ints[_ORDER, i] = moment, kind, q[_SCHEDULED]
    ints[_HEAP, q[_EVENTS]] = i
    q[_EVENTS] += 1
    _settle(x, ints, q[_EVENTS], q[_EVENTS] - 1)


@_small()
def _cancel(x, ints, q, i):
    place = ints[_PLACE, i]
    q[_EVENTS] -= 1
    if place < q[_EVENTS]:
        ints[_HEAP, place] = ints[_HEAP, q[_EVENTS]]
        _settle(x, ints, q[_EVENTS], place)


@_small()
def _refill(formula, table, lists, g, c, m, t, dt, x, ints, supply, stock, z, i):
    which = supply[i, 0]
    random = table[which, 1] > 0
    size = supply[i, 2] if random else _ONE
    _compute(formula, table, lists, g, which, c, t, dt, m, x, ints[_HEAP], size, z, stock[i])
    supply[i, 1] = size
    supply[i, 2] = min(_BLOCK, 2 * supply[i, 2])
    if not random:
        supply[i, 3] = 1


@_small(error_model="numpy")
def _take(formula, table, lists, g, c, m, t, dt, x, ints, q, supply, stock, z, i):
    """The next value of an expression; see ``_Supply``. A bad one sets a flag."""
    if supply[i, 3]:
        return stock[i, 0]
    if not supply[i, 1]:
        _refill(formula, table, lists, g, c, m, t, dt, x, ints, supply, stock, z, i)
    supply[i, 1] -= 1
    value = stock[i, supply[i, 1]]
    if not 0 <= value < _INF:
        q[_WRONG] = 1
        return 0.0
    return value


@_small()
def _begin(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, i, now,
):  # fmt: skip
    """Start the service of customer ``i``."""
    ns = spec[p + 2]
    stage = ints[_STAGE, i]
    row = p + spec[p + 7] + 6 * stage
    r[1 + stage] += now - x[_SINCE, i]
    q[_COUNTS + 2 * ns + stage] += 1
    q[_COUNTS + ns + stage] += 1
    if spec[row + 2] >= 0:
        q[_COUNTS + 3 * ns + 5 * spec[row + 2]] += spec[row + 3]
    length = _take(formula, table, lists, g, c, m, t, dt, x, ints, q, supply, stock, z, spec[row])
    _schedule(x, ints, q, i, now + length, _NONE)


@_small()
def _leave_line(spec, p, ints, q, i):
    ns = spec[p + 2]
    stage = ints[_STAGE, i]
    line = _COUNTS + 3 * ns + 5 * spec[p + spec[p + 7] + 6 * stage + 2]
    before, after = ints[_BEFORE, i], ints[_AFTER, i]
    if before >= 0:
        ints[_AFTER, before] = after
    else:
        q[line + 3] = after
    if after >= 0:
        ints[_BEFORE, after] = before
    else:
        q[line + 4] = before
    q[line + 2] -= 1
    q[_COUNTS + stage] -= 1


@_small()
def _serve(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, resource, now,
):  # fmt: skip
    """Give free units to those at the front of the line."""
    line = _COUNTS + 3 * spec[p + 2] + 5 * resource
    while q[line + 3] >= 0:
        i = q[line + 3]
        row = p + spec[p + 7] + 6 * ints[_STAGE, i]
        if q[line + 1] - q[line] < spec[row + 3]:
            return
        _leave_line(spec, p, ints, q, i)
        if spec[row + 1] >= 0:
            _cancel(x, ints, q, i)
        _begin(
            formula, table, lists, spec, p, g, c, m, t, dt,
            x, ints, q, r, supply, stock, z, i, now,
        )  # fmt: skip


@_small()
def _join(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, i, stage, now,
):  # fmt: skip
    """Enter a stage: be served at once or wait."""
    row = p + spec[p + 7] + 6 * stage
    ints[_STAGE, i], x[_SINCE, i] = stage, now
    line = _COUNTS + 3 * spec[p + 2] + 5 * spec[row + 2]
    if spec[row + 2] < 0 or (not q[line + 2] and q[line + 1] - q[line] >= spec[row + 3]):
        _begin(
            formula, table, lists, spec, p, g, c, m, t, dt,
            x, ints, q, r, supply, stock, z, i, now,
        )  # fmt: skip
        return
    last = q[line + 4]
    ints[_BEFORE, i], ints[_AFTER, i] = last, -1
    if last >= 0:
        ints[_AFTER, last] = i
    else:
        q[line + 3] = i
    q[line + 4] = i
    q[line + 2] += 1
    q[_COUNTS + stage] += 1
    if spec[row + 1] >= 0:
        length = _take(
            formula, table, lists, g, c, m, t, dt,
            x, ints, q, supply, stock, z, spec[row + 1],
        )  # fmt: skip
        _schedule(x, ints, q, i, now + length, _ONE)


@_small()
def _forget(ints, q, i):
    ints[_AFTER, i] = q[_FREE]
    q[_FREE] = i
    q[_INSIDE] -= 1


@_small()
def _choose(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, stage,
):  # fmt: skip
    """The stage that follows, or -1."""
    row = p + spec[p + 7] + 6 * stage
    routes, count = p + spec[row + 4], spec[row + 5]
    if spec[routes + 1] < 0:
        return spec[routes]
    shares = 1 + spec[p + 2]  # work space after the waits
    total = 0.0
    for j in range(count):
        r[shares + j] = _take(
            formula, table, lists, g, c, m, t, dt,
            x, ints, q, supply, stock, z, spec[routes + 2 * j + 1],
        )  # fmt: skip
        total += r[shares + j]
    if total <= 0:
        q[_WRONG] = 1
        return -1
    draw = g.random() * total if count > 1 else 0.0
    chosen = -1
    for j in range(count):
        if r[shares + j] > 0:
            chosen = spec[routes + 2 * j]
            draw -= r[shares + j]
            if draw < 0:
                break
    return chosen


@_small()
def _finish(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, i, now,
):  # fmt: skip
    ns = spec[p + 2]
    stage = ints[_STAGE, i]
    row = p + spec[p + 7] + 6 * stage
    q[_COUNTS + ns + stage] -= 1
    if spec[row + 2] >= 0:
        q[_COUNTS + 3 * ns + 5 * spec[row + 2]] -= spec[row + 3]
        _serve(
            formula, table, lists, spec, p, g, c, m, t, dt,
            x, ints, q, r, supply, stock, z, spec[row + 2], now,
        )  # fmt: skip
    following = _choose(
        formula, table, lists, spec, p, g, c, m, t, dt,
        x, ints, q, r, supply, stock, z, stage,
    )  # fmt: skip
    if following >= 0:
        _join(
            formula, table, lists, spec, p, g, c, m, t, dt,
            x, ints, q, r, supply, stock, z, i, following, now,
        )  # fmt: skip
        return
    q[_LEFT] += 1
    r[0] += now - x[_ARRIVED, i]
    _forget(ints, q, i)


@_small()
def _give_up(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, i, now,
):  # fmt: skip
    stage = ints[_STAGE, i]
    _leave_line(spec, p, ints, q, i)
    r[1 + stage] += now - x[_SINCE, i]
    q[_COUNTS + 2 * spec[p + 2] + stage] += 1
    q[_GAVE_UP] += 1
    _forget(ints, q, i)
    _serve(
        formula, table, lists, spec, p, g, c, m, t, dt,
        x, ints, q, r, supply, stock, z, spec[p + spec[p + 7] + 6 * stage + 2], now,
    )  # fmt: skip


@njit(cache=True, nogil=True)
def _more_room(x, ints, q, need):
    """Room for more customers; free places form a list."""
    old = x.shape[1]
    wide = max(old + need, 2 * old, 64)
    x, ints = _wider(x, wide), _wider(ints, wide)
    for i in range(wide - 1, old - 1, -1):
        ints[_AFTER, i] = q[_FREE]
        q[_FREE] = i
    return x, ints


@_small()
def _enter(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, z, moment, now,
):  # fmt: skip
    """A new customer. The free list must not be empty."""
    i = q[_FREE]
    q[_FREE] = ints[_AFTER, i]
    x[_ARRIVED, i] = moment
    _join(
        formula, table, lists, spec, p, g, c, m, t, dt,
        x, ints, q, r, supply, stock, z, i, _NONE, now,
    )  # fmt: skip


@njit(cache=True, nogil=True, error_model="numpy")
def _step_process(
    formula, table, lists, spec, p, g, c, m, t, dt, x, ints, q, r, supply, stock, seen, z, unserved
):
    """Handle the events of one step; see ``_Queueing.advance``. Returns a code and the arrays."""
    ns, nr = spec[p + 2], spec[p + 3]
    now, end = t, t + dt
    if unserved:
        x, ints = _more_room(x, ints, q, unserved)
    for i in range(spec[p + 8]):
        which = supply[i, 0]
        first, same = table[which, 5], table[which, 3] == 0 and supply[i, 4] == 1
        for j in range(table[which, 4]):
            given = m[lists[first + j]]
            same = same and given == seen[i, j]
            seen[i, j] = given
        if not same:
            supply[i, 1], supply[i, 3], supply[i, 4] = 0, 0, 1
            supply[i, 2] = max(1, supply[i, 2] // 2)
    value = np.empty(1)
    for k in range(nr):
        which = spec[p + spec[p + 6] + k]
        _compute(formula, table, lists, g, which, c, t, dt, m, x, ints[_HEAP], _ONE, z, value)
        if not _positive(value, _ONE):
            return FAULT, x, ints
        q[_COUNTS + 3 * ns + 5 * k + 1] = int(min(np.floor(value[0] + 1e-9), 4e18))
        _serve(
            formula, table, lists, spec, p, g, c, m, t, dt,
            x, ints, q, r, supply, stock, z, k, now,
        )  # fmt: skip
    for _ in range(unserved):
        _enter(
            formula, table, lists, spec, p, g, c, m, t, dt,
            x, ints, q, r, supply, stock, z, now, now,
        )  # fmt: skip

    _compute(formula, table, lists, g, spec[p + 5], c, t, dt, m, x, ints[_HEAP], _ONE, z, value)
    if not _positive(value, _ONE) or value[0] * (end - now) > MAX_ARRIVALS:
        return FAULT, x, ints
    count = g.poisson(value[0] * (end - now))
    moments = np.empty(count)
    for i in range(count):
        moments[i] = g.random()
    moments.sort()
    for i in range(count):
        moments[i] = t + moments[i] * (end - t)
    following = at_once = 0
    while not q[_WRONG]:
        arrival = moments[following] if following < count else _INF
        first = ints[_HEAP, 0] if q[_EVENTS] else -1
        if first >= 0 and x[_MOMENT, first] <= arrival:
            moment = x[_MOMENT, first]
            if moment > end:
                break
            at_once = at_once + 1 if moment <= now else 0
            if at_once > MAX_EVENTS_AT_ONCE:
                return FAULT, x, ints
            now = max(now, moment)
            _cancel(x, ints, q, first)
            if ints[_KIND, first] == 0:
                _finish(
                    formula, table, lists, spec, p, g, c, m, t, dt,
                    x, ints, q, r, supply, stock, z, first, now,
                )  # fmt: skip
            else:
                _give_up(
                    formula, table, lists, spec, p, g, c, m, t, dt,
                    x, ints, q, r, supply, stock, z, first, now,
                )  # fmt: skip
        elif arrival <= end:
            now = max(now, arrival)
            following += 1
            q[_CAME] += 1
            q[_INSIDE] += 1
            if q[_INSIDE] > spec[p + 4]:
                return FAULT, x, ints
            if q[_FREE] < 0:
                x, ints = _more_room(x, ints, q, _ONE)
            _enter(
                formula, table, lists, spec, p, g, c, m, t, dt,
                x, ints, q, r, supply, stock, z, now, now,
            )  # fmt: skip
        else:
            break
    return (FAULT if q[_WRONG] else OK), x, ints


@_small(error_model="numpy")
def _report_process(spec, p, q, r, out):
    ns, nr = spec[p + 2], spec[p + 3]
    out[0], out[1], out[2], out[3] = q[_CAME], q[_LEFT], q[_GAVE_UP], q[_INSIDE]
    out[4] = r[0] / q[_LEFT] if q[_LEFT] else 0.0
    for i in range(ns):
        waits = q[_COUNTS + 2 * ns + i]
        out[5 + 3 * i] = q[_COUNTS + i]
        out[6 + 3 * i] = q[_COUNTS + ns + i]
        out[7 + 3 * i] = r[1 + i] / waits if waits else 0.0
    for k in range(nr):
        used, capacity = q[_COUNTS + 3 * ns + 5 * k], q[_COUNTS + 3 * ns + 5 * k + 1]
        share = min(1.0, used / capacity) if capacity else (1.0 if used > 0 else 0.0)
        out[5 + 3 * ns + k] = share
    return 5 + 3 * ns + nr


# -- the run -------------------------------------------------------------------------------


@_small()
def _number(rows):
    for i in range(len(rows)):
        rows[i] = i


@_small()
def _most(table, column):
    most = 1
    for i in range(len(table)):
        most = max(most, table[i, column])
    return most


@njit(cache=True, nogil=True)
def _set_up_process(spec, p, table, n):
    ns, nr, supplies = spec[p + 2], spec[p + 3], spec[p + 8]
    x, ints = np.empty((3, 0)), np.empty((7, 0), np.int64)
    q = np.zeros(_COUNTS + 3 * ns + 5 * nr, np.int64)
    q[_CAME] = q[_INSIDE] = n
    q[_FREE] = -1
    for j in range(nr):
        line = _COUNTS + 3 * ns + 5 * j
        q[line + 3] = q[line + 4] = -1
    r = np.zeros(2 + 2 * ns)  # the last ones for the shares of all routes
    supply = np.zeros((supplies, 5), np.int64)
    for j in range(supplies):
        supply[j, 0], supply[j, 2] = spec[p + spec[p + 9] + j], 1
    stock = np.empty((supplies, _BLOCK))
    seen = np.empty((supplies, _most(table, 4)))
    return x, stock, seen, np.empty((_most(table, 1), _BLOCK)), ints, q, r, supply


@njit(cache=True, nogil=True)
def _set_up_agents(spec, p, table, columns, states, pointers, ends, n):
    """Arrays of a population that has started."""
    na, ns, stays = spec[p + 2], spec[p + 3], spec[p + 4]
    # Room for growth only where agents can arrive.
    wide = max(1, n if spec[p + 9] < 0 else n + n // 4 + 64)
    a = np.zeros((na + 4 + 2 * ns + stays, wide))
    for k in range(na + 1):
        _copy(a[k], columns[k * n :], n)
    _copy(a[na + 3 + 2 * ns], columns[(na + 1) * n :], n)
    for k in range(na + 4 + 2 * ns, len(a)):
        _fill(a[k], np.nan, wide)
    ints = np.empty((7, wide), np.int64)
    _copy(ints[0], states, n)
    _number(ints[1])
    if ns:
        for i in range(n):
            a[na + 3 + states[i], i] = 1.0
    if spec[p + 8]:
        for i in range(n):
            a[na + 2, i] = pointers[i + 1] - pointers[i]
            if ns:
                for e in range(pointers[i], pointers[i + 1]):
                    a[na + 3 + ns + states[ends[e]], i] += 1.0
    draws = _most(table, 1)
    b, w = np.empty((max(1, na), wide)), np.empty((4 + spec[p + 23], wide))
    return a, b, w, np.empty((draws, wide)), ints


@njit(cache=True, nogil=True)
def simulate(
    rhs, observe, formula, method, clock, c, y, d, first, lags, offsets, history, noise, floors,
    shocked, pattern, widths, chosen, visible, out, groups, state, others, generators, signal,
):  # fmt: skip
    """One run from start to end. Returns a code; saved values go to ``out[row, place]``.

    ``widths`` counts the values of ``observe`` and those that groups read. ``signal`` holds the
    steps done, for whoever watches, and a request to stop.
    """
    spec, starts, table, lists = groups
    sizes, places, columns, states, pointers, ends = state
    steps, every = clock
    ns, nd, nn, nb = len(y), len(d), noise.shape[1], len(others)
    h, v = np.empty(nn + nd + nb), np.empty(widths[0])
    count = len(starts)
    reads = nd + len(shocked)
    x = np.empty(reads + widths[1] + 1)
    k, w = np.empty((7, ns)), np.empty((4, ns))
    fault, size = np.zeros(1, np.int64), np.full(1, _INF)
    t0, dt = c[-3], c[-1]
    root = np.sqrt(dt)

    # Lists of arrays: a population has its own size, which may change.
    A = []
    B = []
    W = []
    Z = []
    N = []
    Q = []
    R = []
    S = []
    L = []
    for i in range(count):
        p, n = starts[i], sizes[i, 0]
        near, far = pointers[places[i, 2] :], ends[places[i, 3] :]
        if spec[p] == 0:
            a, b, ww, z, ints = _set_up_agents(
                spec, p, table, columns[places[i, 0] :], states[places[i, 1] :], near, far, n
            )
            q, r, s = np.array([n, sizes[i, 1]]), np.empty(spec[p + 5]), np.empty((0, 0), np.int64)
        else:
            a, b, ww, z, ints, q, r, s = _set_up_process(spec, p, table, n)
        L.append((near, far))
        A.append(a)
        B.append(b)
        W.append(ww)
        Z.append(z)
        N.append(ints)
        Q.append(q)
        R.append(r)
        S.append(s)

    for n in range(steps + 1):
        signal[0] = n
        if signal[1]:
            return STOPPED
        t = t0 + n * dt
        th = t + 0.5 * dt
        for i in range(nn):
            h[i] = noise[n, i]
        _copy(h[nn:], d, nd)
        _copy(h[nn + nd :], others, nb)
        _derivative(observe, c, t, th, y, h, v, k[0], x, fault)
        if n % every == 0:
            row = n // every
            for i in visible:
                if not np.isfinite(v[i]):
                    return FAULT
            for i in range(len(chosen)):
                out[row, i] = v[chosen[i]]
        if fault[0]:
            return FAULT
        if n == steps:
            break
        code = OK
        if method < 3:
            _explicit(rhs, method, c, t, th, y, h, v, x, fault, dt, k, w)
        else:
            code = _controlled(rhs, method, c, t, th, y, h, v, x, fault, dt, size, k, w, pattern)
        if code != OK or fault[0]:
            return FAULT
        _remember(y, d, x, root, shocked, floors, lags, first, offsets, history, n)
        filled = 0
        for i in range(count):
            p, g = starts[i], generators[i]
            m = x[reads + spec[p + 1] :]
            if spec[p] == 0:
                _fill(R[i], 0.0, spec[p + 5])
                code = _step_agents(
                    formula, table, lists, spec, p, g, c, m, t, dt,
                    A[i], B[i], W[i], Z[i], N[i], Q[i], L[i], R[i],
                )  # fmt: skip
                if code == OK and spec[p + 9] >= 0:
                    code, A[i], B[i], W[i], Z[i], N[i] = _arrive(
                        formula, table, lists, spec, p, g, c, m, t, dt,
                        A[i], B[i], W[i], Z[i], N[i], Q[i],
                    )  # fmt: skip
                if code == OK:
                    filled += _report_agents(spec, p, A[i], N[i][0], Q[i], R[i], others[filled:])
            else:
                code, A[i], N[i] = _step_process(
                    formula, table, lists, spec, p, g, c, m, t, dt, A[i], N[i],
                    Q[i], R[i], S[i], B[i], W[i], Z[i], sizes[i, 0] if n == 0 else 0,
                )  # fmt: skip
                if code == OK:
                    filled += _report_process(spec, p, Q[i], R[i], others[filled:])
            if code != OK:
                return code
    return OK
