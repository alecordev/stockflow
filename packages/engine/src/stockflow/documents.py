"""Reports as PDF and Word files, made by Pandoc and LaTeX from the page of :mod:`.report`.

Both programs are optional. The tables and equations are those of the HTML report, so there is one
description of what a report says. Text of a model reaches Pandoc as escaped HTML and never as
Markdown or TeX, and TeX runs without a shell and without files outside its folder.
"""

from __future__ import annotations

import base64
import contextlib
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from .charts import build_figures, render
from .errors import StockflowError
from .report import static_report
from .results import RunOutput

DocumentFormat = Literal["pdf", "docx"]
MEDIA_TYPES: dict[DocumentFormat, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
#: Programs that each format needs.
_NEEDS: dict[DocumentFormat, tuple[str, ...]] = {"pdf": ("pandoc", "xelatex"), "docx": ("pandoc",)}
_PICTURES: dict[DocumentFormat, Literal["pdf", "png"]] = {"pdf": "pdf", "docx": "png"}
# Matplotlib brings this font: the document matches its charts and shows Greek and Cyrillic.
_FONTS = ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf",
          "DejaVuSans-BoldOblique.ttf", "DejaVuSansMono.ttf")  # fmt: skip
_PREAMBLE = r"""
\usepackage{etoolbox}
\AtBeginEnvironment{longtable}{\footnotesize}
\setlength{\emergencystretch}{3em}
\sloppy
\newcommand{\fitted}[1]{\sbox0{\(\displaystyle #1\)}%
  \ifdim\wd0>\linewidth\resizebox{\linewidth}{!}{\usebox0}\else\usebox0\fi}
"""
_EQUATION = re.compile(r"^\\\((.*)\\\)$", re.MULTILINE)
_LATEX_OPTIONS = {
    "documentclass": "article",
    "papersize": "a4",
    "geometry": "margin=2cm",
    "colorlinks": "true",
    "mainfont": "DejaVuSans",
    "mainfontoptions": "Path=./,Extension=.ttf,BoldFont=*-Bold,ItalicFont=*-Oblique,"
    "BoldItalicFont=*-BoldOblique,Scale=0.85",
    "monofont": "DejaVuSansMono",
    "monofontoptions": "Path=./,Extension=.ttf,Scale=0.85",
}
_running: set[subprocess.Popen[bytes]] = set()
_lock = threading.Lock()
_stopped = threading.Event()


class DocumentError(StockflowError):
    """The document could not be made."""


class MissingProgram(DocumentError):
    """A program that the format needs is not installed."""


def available() -> list[DocumentFormat]:
    """Formats whose programs are installed."""
    return [name for name in _NEEDS if not _missing(name)]


def _missing(format: DocumentFormat) -> list[str]:
    return [program for program in _NEEDS[format] if shutil.which(program) is None]


def pictures(output: RunOutput, format: DocumentFormat) -> list[bytes]:
    """The charts of a run as the format needs them. Matplotlib is not safe in several threads."""
    return [render(figure, _PICTURES[format]) for figure in build_figures(output)]


def write_document(
    output: RunOutput,
    format: DocumentFormat,
    charts: Sequence[bytes],
    equations: Sequence[Mapping[str, str]] | None = None,
    timeout: float = 120,
) -> bytes:
    """The report of a run as a file. ``charts`` come from :func:`pictures`.

    Raises :class:`MissingProgram` or :class:`DocumentError`.
    """
    if missing := _missing(format):
        raise MissingProgram(f"a {format} report needs {' and '.join(missing)}: install it first")
    end = time.monotonic() + timeout
    with tempfile.TemporaryDirectory(prefix="stockflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        if format == "docx":
            sources = [
                f"data:image/png;base64,{base64.b64encode(chart).decode()}" for chart in charts
            ]
            _page(folder, output, sources, equations)
            _call(["pandoc", *_reading(), "--to=docx", "--output=report.docx"], folder, end)
        else:
            sources = [f"chart-{number}.pdf" for number in range(1, len(charts) + 1)]
            for source, chart in zip(sources, charts, strict=True):
                (folder / source).write_bytes(chart)
            _page(folder, output, sources, equations)
            _typeset(folder, end)
        return (folder / f"report.{format}").read_bytes()


def _page(
    folder: Path,
    output: RunOutput,
    sources: Sequence[str],
    equations: Sequence[Mapping[str, str]] | None,
) -> None:
    page = static_report(output, sources, equations)
    (folder / "report.html").write_text(page, encoding="utf-8")


def _reading() -> list[str]:
    return ["report.html", "--sandbox", "--from=html", "--standalone"]


def _typeset(folder: Path, end: float) -> None:
    import matplotlib

    fonts = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    for font in _FONTS:
        shutil.copy(fonts / font, folder)
    (folder / "preamble.tex").write_text(_PREAMBLE, encoding="utf-8")
    options = [f"--variable={key}:{value}" for key, value in _LATEX_OPTIONS.items()]
    options += ["--to=latex", "--wrap=none", "--include-in-header=preamble.tex"]
    _call(["pandoc", *_reading(), *options, "--output=report.tex"], folder, end)
    source = folder / "report.tex"
    source.write_text(_EQUATION.sub(_fit, source.read_text("utf-8")), encoding="utf-8")
    command = ["xelatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error"]
    for _ in range(2):  # the second time with the widths of tables and the bookmarks
        _call([*command, "report.tex"], folder, end)


def _fit(match: re.Match[str]) -> str:
    """Keep an equation on the page: lists of points break after commas, others shrink."""
    formula = match[1]
    if r",\;" in formula:
        return rf"\({formula.replace(r',\;', r',\;\allowbreak ')}\)"
    return rf"\fitted{{{formula}}}"


def _call(command: Sequence[str], folder: Path, end: float) -> None:
    """Run a program to its end, or end it when the time is up or :func:`stop` is called."""
    # "p" keeps TeX from reading and writing outside its own folder.
    environment = {**os.environ, "openin_any": "p", "openout_any": "p"}
    log = folder / "program.log"  # a file cannot fill up and block, as a pipe can
    with log.open("wb") as sink:
        with _lock:  # so that `stop` sees every program that starts
            if _stopped.is_set():
                raise DocumentError("no more reports are written: the service is stopping")
            process = subprocess.Popen(
                command, cwd=folder, env=environment,
                stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
            )  # fmt: skip
            _running.add(process)
        if sys.platform == "linux":  # holds also when nobody is left to end the program
            import resource

            seconds = max(1, math.ceil(end - time.monotonic()))
            with contextlib.suppress(OSError):  # it may be over already
                resource.prlimit(process.pid, resource.RLIMIT_CPU, (seconds, seconds))
        try:
            code = process.wait(max(0.0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise DocumentError(f"{command[0]} needs too long for this report") from None
        finally:
            with _lock:
                _running.discard(process)
            if process.poll() is None:
                process.kill()
                process.wait()
    if code != 0:
        lines = log.read_text("utf-8", errors="replace").splitlines()
        errors = [line for line in lines if line.startswith("!")]
        reason = [*errors[:1], *lines[-1:], "it gave no reason"][0]
        raise DocumentError(f"{command[0]} could not make the report: {reason.strip()[:300]}")


def start() -> None:
    """Allow reports again after :func:`stop`, for a service that starts twice in one process."""
    _stopped.clear()


def stop() -> None:
    """End all programs that are still running and start no more: a service shuts down."""
    with _lock:
        _stopped.set()
        for process in _running:
            process.kill()
