"""Stories: check that every block fits the run that it shows."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from stockflow.compiler import CompiledModel
from stockflow.errors import Issue, ModelError
from stockflow.results import RunOutput

from .schemas import ChartBlock, MapBlock, NumbersBlock, SlidersBlock, StoryBody, TextBlock

#: Finds the model and the results of a run; None if it does not exist or has not succeeded.
Find = Callable[[str], tuple[CompiledModel, RunOutput] | None]


def shown_runs(blocks: list[dict[str, Any]]) -> list[str]:
    return list(dict.fromkeys(block["run_id"] for block in blocks if "run_id" in block))


def check_story(story: StoryBody, find: Find) -> None:
    """Raises :class:`ModelError` with the place of every problem."""
    issues: list[Issue] = []
    for index, block in enumerate(story.blocks):
        if isinstance(block, TextBlock):
            continue
        path = f"blocks.{index}"
        found = find(block.run_id)
        if found is None:
            issues.append(Issue(f"{path}.run_id", "there is no finished run with this id"))
            continue
        issues += [Issue(f"{path}.{key}", text) for key, text in _problems(block, *found)]
    if issues:
        raise ModelError(issues)


def _problems(block: Any, model: CompiledModel, output: RunOutput) -> list[tuple[str, str]]:
    found = []
    datasets = {d["name"] for d in output.meta.get("datasets", [])}
    if isinstance(block, ChartBlock | NumbersBlock | MapBlock) and not datasets:
        return [("run_id", "this kind of run has no curves: choose a simulation")]
    wanted: list[str] = []
    if isinstance(block, ChartBlock):
        wanted = block.datasets
    elif isinstance(block, NumbersBlock | MapBlock):
        wanted = [block.dataset]
    if unknown := sorted(set(wanted) - datasets):
        found.append(("dataset", f"the run has no dataset '{unknown[0]}'"))
    if isinstance(block, ChartBlock):
        if (block.chart is None) == (not block.variables):
            found.append(("chart", "give either a chart of the model or variables"))
        elif block.chart not in {None, *(c["id"] for c in output.meta["charts"])}:
            found.append(("chart", f"the run has no chart '{block.chart}'"))
    if isinstance(block, ChartBlock | NumbersBlock | SlidersBlock):
        if not block.variables and not isinstance(block, ChartBlock):
            found.append(("variables", "choose at least one variable"))
        try:
            model.resolve_outputs(block.variables)
        except ModelError as error:
            found.append(("variables", error.issues[0].message))
    if isinstance(block, SlidersBlock):
        if not block.constants:
            found.append(("constants", "choose at least one constant"))
        if unknown := sorted(set(block.constants) - model.constants.keys()):
            found.append(("constants", f"'{unknown[0]}' is not a constant of the model"))
    if isinstance(block, MapBlock) and block.map not in model.model.maps:
        found.append(("map", f"the model has no map '{block.map}'"))
    return found
