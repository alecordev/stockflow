"""PDF and Word reports. Pandoc and LaTeX are replaced, except in the last tests."""

import io
import sys
import threading
import time
import zipfile

import pytest

from stockflow import compile_model, documents, loads, run_scenarios, symbolic
from stockflow.documents import DocumentError, MissingProgram, write_document
from stockflow.report import static_report
from stockflow.results import from_simulations

HOSTILE = r"\\input{/etc/passwd} & <script>alert(1)</script> $x$"


@pytest.fixture(scope="module")
def model():
    source = f"""name: tank
title: '{HOSTILE}'
time: {{stop: 4, step: 1}}
constants: {{k: 2}}
stocks: {{s: {{initial: 1, inflows: [f]}}}}
flows: {{f: k}}
"""
    return compile_model(loads(source, "yaml"))


@pytest.fixture(scope="module")
def output(model):
    return from_simulations(model, run_scenarios(model))


@pytest.fixture
def programs(monkeypatch):
    """Commands that would run; each writes the file that is expected of it."""
    calls = []

    def call(command, folder, end):
        calls.append(list(command))
        if command[0] == "pandoc":
            target = next(a for a in command if a.startswith("--output=")).split("=")[1]
            (folder / target).write_text("\\(a = b\\)\n\\((0,0),\\;(1,1)\\)\n", encoding="utf-8")
        else:
            calls.append((folder / "report.tex").read_text(encoding="utf-8"))
            (folder / "report.pdf").write_bytes(b"%PDF")

    monkeypatch.setattr(documents, "_call", call)
    monkeypatch.setattr(documents.shutil, "which", lambda name: name)
    return calls


def test_formats_depend_on_the_installed_programs(monkeypatch, output):
    installed = set()
    monkeypatch.setattr(documents.shutil, "which", lambda name: name if name in installed else None)
    assert documents.available() == []
    with pytest.raises(MissingProgram, match="pandoc and xelatex"):
        write_document(output, "pdf", [])
    installed.add("pandoc")
    assert documents.available() == ["docx"]
    installed.add("xelatex")
    assert documents.available() == ["pdf", "docx"]


def test_pdf_goes_through_latex_twice_without_a_shell(programs, output):
    assert write_document(output, "pdf", [b"chart"]) == b"%PDF"
    pandoc, first, text, second, _ = programs
    assert {"--sandbox", "--from=html", "--to=latex"} <= set(pandoc)
    assert first == second
    assert {"-no-shell-escape", "-halt-on-error"} <= set(first)
    assert r"\fitted{a = b}" in text
    assert r"\((0,0),\;\allowbreak (1,1)\)" in text


def test_word_needs_pandoc_only(programs, output):
    assert write_document(output, "docx", [b"chart"])
    assert [command[0] for command in programs] == ["pandoc"]
    assert "--to=docx" in programs[0]


def test_pictures_have_the_kind_that_the_format_needs(output):
    assert all(p.startswith(b"%PDF") for p in documents.pictures(output, "pdf"))
    assert all(p.startswith(b"\x89PNG") for p in documents.pictures(output, "docx"))


def test_the_page_escapes_text_and_shortens_long_tables(output, monkeypatch):
    page = static_report(output, ['a"b.pdf'], [])
    assert "<script>" not in page
    assert 'src="a&quot;b.pdf"' in page
    monkeypatch.setattr("stockflow.report._MOST_ROWS", 1)
    assert "The first 1 of 2 rows." in static_report(output, [])


def program(text):
    return [sys.executable, "-c", text]


def test_a_failing_program_gives_its_reason(tmp_path):
    text = "print('start'); print('! Undefined control sequence.'); raise SystemExit(1)"
    with pytest.raises(DocumentError, match="! Undefined control sequence"):
        documents._call(program(text), tmp_path, time.monotonic() + 30)


def test_a_slow_program_is_ended(tmp_path):
    with pytest.raises(DocumentError, match="too long"):
        documents._call(program("import time; time.sleep(60)"), tmp_path, time.monotonic() + 0.5)
    assert not documents._running


def test_stop_ends_a_running_program(tmp_path):
    failed = []

    def work():
        try:
            documents._call(program("import time; time.sleep(60)"), tmp_path, time.monotonic() + 60)
        except DocumentError as error:
            failed.append(error)

    thread = threading.Thread(target=work)
    thread.start()
    while not documents._running:
        time.sleep(0.01)
    documents.stop()
    thread.join(20)
    assert failed
    assert not documents._running
    documents.start()


def test_no_program_starts_after_stop(tmp_path):
    command = [sys.executable, "-c", "open('ran', 'w')"]
    documents.stop()
    try:
        with pytest.raises(DocumentError, match="stopping"):
            documents._call(command, tmp_path, time.monotonic() + 20)
    finally:
        documents.start()
    assert not (tmp_path / "ran").exists()
    documents._call(command, tmp_path, time.monotonic() + 20)
    assert (tmp_path / "ran").exists()


@pytest.mark.skipif("docx" not in documents.available(), reason="needs Pandoc")
def test_real_word_file(model, output):
    charts = documents.pictures(output, "docx")
    content = write_document(output, "docx", charts, symbolic.equations(model))
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        text = book.read("word/document.xml").decode()
        assert len([n for n in book.namelist() if n.startswith("word/media/")]) == len(charts)
    assert "input{/etc/passwd}" in text
    assert "<m:oMath>" in text


@pytest.mark.skipif("pdf" not in documents.available(), reason="needs Pandoc and XeLaTeX")
def test_real_pdf(model, output):
    charts = documents.pictures(output, "pdf")
    content = write_document(output, "pdf", charts, symbolic.equations(model))
    assert content.startswith(b"%PDF")
    assert content.rstrip().endswith(b"%%EOF")
