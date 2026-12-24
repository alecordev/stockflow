"""Which stock depends on which, and what the implicit method gains from it.

A finite-difference Jacobian needs one evaluation per stock, and a full matrix a number of
operations that grows with the cube of their number. Most models need far less, because a net flow
reads few stocks. Columns that have no row in common are measured together (Curtis, Powell and
Reid), and the matrix is factorised within a pattern that is found once per model, in an order that
keeps it sparse.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from .expressions import names

if TYPE_CHECKING:
    from .compiler import CompiledModel

Pattern = tuple[np.ndarray, ...]

_SMALL = 24  # stocks; below, a full matrix is as fast
_OVERHEAD = 5  # cost of an operation through an index, relative to one in a full matrix


def dependencies(compiled: CompiledModel) -> list[list[int]]:
    """For each stock the stocks that its net flow reads, directly or not, in ascending order."""
    # Sets as bits of an integer: fast to join, also with thousands of stocks.
    stocks = compiled.ids("stock")
    found = {name: 1 << i for i, name in enumerate(stocks)}
    for node_id in compiled.order:
        total = 0
        for name in compiled.nodes[node_id].inputs():
            total |= found.get(name, 0)
        found[node_id] = total
    rows = []
    for node_id in stocks:
        total = 0
        equation = compiled.nodes[node_id].equation
        for name in set(names(equation)) if equation is not None else ():
            total |= found.get(name, 0)
        bits = np.frombuffer(total.to_bytes(len(stocks) // 8 + 1, "little"), dtype=np.uint8)
        rows.append(np.flatnonzero(np.unpackbits(bits, bitorder="little")).tolist())
    return rows


def colour(rows: list[list[int]]) -> list[list[int]]:
    """Groups of columns such that no row has entries in two columns of a group."""
    size = len(rows)
    in_column: list[list[int]] = [[] for _ in range(size)]
    for i, row in enumerate(rows):
        for j in row:
            in_column[j].append(i)
    taken = [0] * size  # colours used in each row, as bits
    groups: list[list[int]] = []
    for j in sorted(range(size), key=lambda j: -len(in_column[j])):
        used = 0
        for i in in_column[j]:
            used |= taken[i]
        chosen = (~used & (used + 1)).bit_length() - 1  # the lowest free one
        if chosen == len(groups):
            groups.append([])
        groups[chosen].append(j)
        for i in in_column[j]:
            taken[i] |= 1 << chosen
    return groups


def _ordering(rows: list[list[int]]) -> np.ndarray:
    """An order of the stocks in which elimination creates few new entries (minimum degree)."""
    from scipy.sparse import csc_array, eye_array
    from scipy.sparse.linalg import splu

    size = len(rows)
    lengths = [len(row) for row in rows]
    where = (np.repeat(np.arange(size), lengths), np.concatenate([[], *rows]).astype(np.int64))
    pattern = csc_array((np.ones(sum(lengths)), where), shape=(size, size))
    # Only the order is used, so the numbers just have to be harmless.
    matrix = csc_array(-(pattern + pattern.T) + (4.0 * size + 1) * eye_array(size))
    order: np.ndarray = np.argsort(splu(matrix, permc_spec="MMD_AT_PLUS_A").perm_c)
    return order


def _eliminate(rows: list[list[int]], order: np.ndarray, limit: float) -> list[list[int]] | None:
    """Columns of every row of the factors, or None if a full matrix is faster."""
    size = len(rows)
    place = np.empty(size, dtype=np.int64)
    place[order] = np.arange(size)
    upper: list[int] = []  # entries right of the diagonal, as bits
    right: list[int] = []  # their number
    found: list[list[int]] = []
    work = 0
    for i, old in enumerate(order.tolist()):
        entries = 1 << i
        for j in rows[old]:
            entries |= 1 << int(place[j])
        left, below = [], entries & ((1 << i) - 1)
        while below:
            k = (below & -below).bit_length() - 1
            left.append(k)
            entries |= upper[k]
            work += right[k] + 1
            below = entries & ((1 << i) - 1) & ~((1 << (k + 1)) - 1)
        if work * _OVERHEAD > limit:
            return None
        above = entries >> (i + 1)
        upper.append(above << (i + 1))
        bits = np.frombuffer(above.to_bytes(size // 8 + 1, "little"), dtype=np.uint8)
        after = (np.flatnonzero(np.unpackbits(bits, bitorder="little")) + i + 1).tolist()
        right.append(len(after))
        found.append([*left, i, *after])
    return found


def make_pattern(rows: list[list[int]], dense: bool | None = None) -> Pattern:
    """What :func:`stockflow.kernels._stiff` reads. ``dense`` overrides the choice of the method.

    Groups of columns (pointers, columns); entries of the Jacobian by column (pointers, rows);
    and, unless the matrix is treated as full: the place of each entry in the factors, the order of
    the stocks, and the factors by row (pointers, columns, places of the diagonal).
    """
    size = len(rows)
    groups = colour(rows)
    in_column: list[list[int]] = [[] for _ in range(size)]
    for i, row in enumerate(rows):
        for j in row:
            in_column[j].append(i)

    def flat(parts: list[list[int]]) -> tuple[np.ndarray, np.ndarray]:
        ends = np.cumsum([0, *map(len, parts)]).astype(np.int64)
        return ends, np.array([i for part in parts for i in part], dtype=np.int64)

    base = (*flat(groups), *flat(in_column))
    factors = None
    if dense is False or (dense is None and size >= _SMALL):
        order = _ordering(rows)
        factors = _eliminate(rows, order, size**3 / 3 if dense is None else np.inf)
    if factors is None:
        return (*base, *(np.empty(0, dtype=np.int64) for _ in range(5)))
    place = np.empty(size, dtype=np.int64)
    place[order] = np.arange(size)
    pointers, columns = flat(factors)
    at = [{j: k for k, j in enumerate(row, int(pointers[i]))} for i, row in enumerate(factors)]
    diagonal = np.array([at[i][i] for i in range(size)], dtype=np.int64)
    targets = [at[place[i]][int(place[j])] for j, column in enumerate(in_column) for i in column]
    return (*base, np.array(targets, dtype=np.int64), order.astype(np.int64),
            pointers, columns, diagonal)  # fmt: skip


def no_pattern() -> Pattern:
    """For the explicit methods, which do not look at it."""
    return tuple(np.empty(0, dtype=np.int64) for _ in range(9))
