"""What the documents print must work: samples, commands, settings and links."""

import re
from pathlib import Path

import pytest

import stockflow as sf
from stockflow.cli import app
from stockflow_api.settings import Settings

ROOT = Path(__file__).parents[1]
SKIPPED = {"node_modules", ".venv", ".next", ".pytest_cache"}
DOCUMENTS = [p for p in ROOT.rglob("*.md") if not SKIPPED & set(p.relative_to(ROOT).parts)]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["README.md", "docs/model-format.md"])
def test_the_main_sample_runs(name: str, tmp_path: Path) -> None:
    sample = re.search(r"```yaml\n(version: 1\n.*?)```", read(name), re.DOTALL)
    assert sample
    path = tmp_path / "model.yaml"
    path.write_text(sample[1], encoding="utf-8")
    assert len(sf.run(sf.compile_model(sf.load(path))).frame) > 1


def test_the_engine_readme_lists_every_command() -> None:
    commands = {
        command.name or command.callback.__name__.replace("_", "-")
        for command in app.registered_commands
        if command.callback
    }
    listed = set(re.findall(r"^stockflow ([a-z-]+)", read("packages/engine/README.md"), re.M))
    assert listed == commands


def test_the_runbook_lists_every_setting() -> None:
    names = {f"STOCKFLOW_{name.upper()}" for name in Settings.model_fields}
    assert names <= set(re.findall(r"`(STOCKFLOW_[A-Z_]+)`", read("RUNBOOK.md")))


def test_links_between_documents_lead_somewhere() -> None:
    broken = [
        f"{document.relative_to(ROOT)}: {target}"
        for document in DOCUMENTS
        for target in re.findall(r"\]\(([^)#\s]+)", document.read_text(encoding="utf-8"))
        if "://" not in target and not (document.parent / target).exists()
    ]
    assert not broken


@pytest.mark.parametrize("name", ["LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"])
def test_every_package_carries_the_licence(name: str) -> None:
    folders = ["packages/engine", "packages/jobs", "apps/backend", "apps/worker", "apps/frontend"]
    assert [f for f in folders if read(f"{f}/{name}") != read(name)] == []
