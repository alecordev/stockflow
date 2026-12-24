"""Run exported programs in their own language and compare them with the engine.

    uv run python scripts/check_exports.py python julia r matlab

Needs ``julia`` with DifferentialEquations, ``Rscript`` with deSolve, or ``octave`` on the path.
Octave stands in for MATLAB. Models with random numbers are skipped, because the generators differ.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

import stockflow as sf
from stockflow.exporters import export_model

EXAMPLES = Path(__file__).parents[1] / "examples"
TOLERANCE = 1e-4  # relative to the largest value; solvers of other languages choose their steps
SUFFIXES = {"python": "py", "julia": "jl", "r": "R", "matlab": "m"}
OCTAVE = "r = {stem}(); dlmwrite('out.csv', r, 'delimiter', ';', 'precision', 17)"
COMMANDS = {
    "python": [sys.executable, "{file}"],
    "julia": ["julia", "{file}"],
    "r": ["Rscript", "{file}"],
    "matlab": ["octave", "--no-gui", "--quiet", "--eval", OCTAVE],
}
#: Added to a program so that it writes a table.
ENDINGS = {
    "python": """
import csv
with open("out.csv", "w", newline="") as f:
    csv.writer(f, delimiter=";").writerows([results, *zip(*results.values())])
""",
    "julia": """
open("out.csv", "w") do f
    println(f, "time;", join(names_, ";"))
    for i in eachindex(times)
        println(f, times[i], ";", join(results[i, :], ";"))
    end
end
""",
    "r": """
write.table(results, "out.csv", sep = ";", row.names = FALSE)
""",
    "matlab": "",
}
# Octave has no tables.
ARRAY2TABLE = "function r = array2table(values, varargin)\n    r = values;\nend\n"


def check(path: Path, language: str) -> str:
    model = sf.compile_model(sf.load(path))
    if model.ids("noise") or model.groups:
        return "skipped"
    stem = "model_" + model.model.name.replace("-", "_")
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / f"{stem}.{SUFFIXES[language]}"
        file.write_text(export_model(model, language) + ENDINGS[language], encoding="utf-8")
        if language == "matlab":
            (Path(folder) / "array2table.m").write_text(ARRAY2TABLE, encoding="utf-8")
        done = subprocess.run(
            [part.format(file=file, stem=stem) for part in COMMANDS[language]],
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=600,
        )
        output = Path(folder) / "out.csv"
        if done.returncode or not output.exists():
            return "FAILED: " + (done.stderr or done.stdout)[-300:].strip()
        header = None if language == "matlab" else 0
        table = pd.read_csv(output, sep=";", index_col=0, header=header)
    expected = sf.run(model).frame
    if language != "matlab":  # there the columns have no names, but the same order
        expected = expected[[str(c) for c in table.columns]]
    if table.shape != expected.shape:
        return f"FAILED: shape {table.shape} instead of {expected.shape}"
    wanted, found = expected.to_numpy(), table.to_numpy(dtype=float)
    worst = float(np.max(np.abs(found - wanted) / (np.abs(wanted).max(axis=0) + 1e-9)))
    return f"{'ok' if worst < TOLERANCE else 'FAILED: differs'} ({worst:.1e})"


def main() -> int:
    languages = sys.argv[1:] or [n for n, c in COMMANDS.items() if shutil.which(c[0])]
    files = [p for p in sorted(EXAMPLES.iterdir()) if p.suffix != ".md"]
    jobs = [(path, language) for language in languages for path in files]
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda job: check(*job), jobs))
    for (path, language), answer in zip(jobs, answers, strict=True):
        print(f"{language:8s} {path.stem:22s} {answer}")
    return int(any(answer.startswith("FAILED") for answer in answers))


if __name__ == "__main__":
    sys.exit(main())
