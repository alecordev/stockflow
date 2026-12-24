"""Compare this engine with PySD on a folder of Vensim models.

    uv run --with pysd python scripts/crosscheck_pysd.py path/to/models

Every .mdl file is simulated twice with Euler: converted to a Stockflow model, and translated by
PySD. The largest relative difference of each shared variable must stay below the tolerance.
Models that draw random numbers cannot match, because the generators differ.
"""

import collections
import hashlib
import logging
import re
import sys
import tempfile
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from stockflow import compile_model, run
from stockflow.simulate import override_time
from stockflow.vensim import _key, convert, decode

TOLERANCE = 1e-6


def compare(path: Path) -> tuple[str, str, str]:
    import pysd

    warnings.filterwarnings("ignore")
    logging.disable(logging.CRITICAL)
    # PySD rejects lookups that repeat a point; Vensim accepts them.
    data = re.sub(rb"(\([^()]+\))(?:[\s\\]*,[\s\\]*\1)+", rb"\1", path.read_bytes())
    text = decode(data)
    try:
        conversion = convert(text, path.stem)
        model = compile_model(conversion.model)
        euler = override_time(model.model.time, {"method": "euler"})
        ours = run(model, time=euler).frame
    except Exception as error:
        return path.name, "not run by Stockflow", str(error).splitlines()[0][:140]
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "model.mdl"
        copy.write_bytes(data)
        try:
            theirs = pysd.read_vensim(str(copy)).run()
        except Exception as error:
            return path.name, "not run by PySD", f"{type(error).__name__}"

    named = conversion.model.variables().items()
    names = {_key(item.label or name.replace("_", " ")): name for name, (_, item) in named}
    compared, differences = 0, []
    for column in theirs.columns:
        name = names.get(_key(column))
        if name not in ours:
            continue
        expected = theirs[column].to_numpy(float)
        actual = np.interp(theirs.index.to_numpy(float), ours.index, ours[name])
        error = np.max(np.abs(expected - actual)) / (np.max(np.abs(expected)) + 1e-9)
        compared += 1
        if error > TOLERANCE:
            differences.append((float(error), name))
    if not differences:
        return path.name, "match", f"{compared} variables"
    kind = "differs (random model)" if "RANDOM" in text.upper() else "DIFFERS"
    error, name = max(differences)
    return path.name, kind, f"{len(differences)} of {compared} variables, worst {name}: {error:.2g}"


def main() -> None:
    unique = {}
    for path in sorted(Path(sys.argv[1]).rglob("*")):
        if path.suffix.lower() == ".mdl":
            unique.setdefault(hashlib.sha256(path.read_bytes()).digest(), path)
    counts: collections.Counter[str] = collections.Counter()
    with ProcessPoolExecutor(4) as pool:
        for name, outcome, detail in pool.map(compare, unique.values()):
            counts[outcome] += 1
            if outcome != "match":
                print(f"{name}: {outcome}: {detail}")
    print(dict(counts))


if __name__ == "__main__":
    main()
