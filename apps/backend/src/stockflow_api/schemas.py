"""Request and response bodies. The contract is documented in ``docs/api.md``."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stockflow.documents import DocumentFormat
from stockflow.schema import (
    CalibrationSpec,
    DiscoverySpec,
    ForecastSpec,
    InformationSpec,
    OptimizationSpec,
    PolicySpec,
    SensitivitySpec,
)
from stockflow.tables import ImportOptions

Format = Literal["yaml", "toml", "json"]
RunKind = Literal[
    "simulate", "sensitivity", "optimize", "calibrate", "policy", "test", "forecast", "discover",
    "information",
]  # fmt: skip
KIND_NAMES: dict[RunKind, str] = {
    "simulate": "Simulation",
    "sensitivity": "Sensitivity",
    "optimize": "Optimization",
    "calibrate": "Calibration",
    "policy": "Policy search",
    "test": "Model tests",
    "forecast": "Forecast check",
    "discover": "Scenario discovery",
    "information": "Value of information",
}
RunStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValidationIssue(BaseModel):
    path: str
    message: str


class SourceBody(Strict):
    source: Annotated[str, Field(min_length=1, max_length=2_000_000)]
    format: Format = "yaml"


class Counts(BaseModel):
    stocks: int
    flows: int
    auxiliaries: int
    constants: int
    lookups: int


class ModelSummary(BaseModel):
    id: str
    name: str
    title: str
    description: str
    tags: list[str]
    builtin: bool
    format: Format
    created_at: str
    updated_at: str
    counts: Counts


class ModelDetail(ModelSummary):
    source: str
    definition: dict[str, Any]
    problems: list[ValidationIssue]


class ValidationResult(BaseModel):
    valid: bool
    errors: list[ValidationIssue]
    warnings: list[ValidationIssue]


class ImportResult(BaseModel):
    source: str
    format: Format = "yaml"
    warnings: list[str]


class GraphNode(BaseModel):
    id: str
    label: str
    kind: str
    unit: str
    doc: str
    equation: str
    x: float | None
    y: float | None


class GraphEdge(BaseModel):
    source: str
    target: str
    type: Literal["flow", "influence"]
    polarity: Literal["+", "-", "?"]


class GraphLoop(BaseModel):
    nodes: list[str]
    polarity: Literal["R", "B", "?"]


class Graph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    loops: list[GraphLoop]


class TimeOverrides(Strict):
    start: float | None = None
    stop: float | None = None
    step: float | None = None
    save_step: float | None = None
    method: str | None = None


Decisions = dict[str, Annotated[list[tuple[float, float]], Field(max_length=1000)]]


class RunRequest(Strict):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    model_id: str
    kind: RunKind = "simulate"
    name: Annotated[str, Field(max_length=200)] = ""
    scenarios: Annotated[list[str], Field(max_length=50)] | None = None
    overrides: dict[str, float] = {}
    time: TimeOverrides | None = None
    seed: Annotated[int, Field(ge=0)] | None = None
    sensitivity: str | SensitivitySpec | None = None
    optimization: str | OptimizationSpec | None = None
    calibration: str | CalibrationSpec | None = None
    policy: str | PolicySpec | None = None
    forecast: str | ForecastSpec | None = None
    discovery: str | DiscoverySpec | None = None
    information: str | InformationSpec | None = None
    decisions: Decisions = {}


class LiveRequest(SourceBody):
    scenarios: Annotated[list[str], Field(max_length=10)] | None = None
    overrides: dict[str, float] = {}
    time: TimeOverrides | None = None
    variables: list[str] | None = None
    max_points: Annotated[int, Field(ge=10, le=5000)] = 400
    decisions: Decisions = {}


class PatchRequest(SourceBody):
    definition: dict[str, Any]


class Document(BaseModel):
    source: str
    format: Format


class RunDocument(Document):
    definition: dict[str, Any]
    graph: Graph


class LatexBody(Strict):
    text: Annotated[str, Field(min_length=1, max_length=20_000)]
    name: Annotated[str, Field(max_length=100)] = "imported"


class DataImportBody(SourceBody):
    options: ImportOptions


Caption = Annotated[str, Field(max_length=2000)]
Names = Annotated[list[str], Field(max_length=50)]


class TextBlock(Strict):
    kind: Literal["text"]
    markdown: Annotated[str, Field(max_length=50_000)]


class ChartBlock(Strict):
    kind: Literal["chart"]
    run_id: str
    chart: str | None = None
    variables: Names = []
    datasets: Names = []
    caption: Caption = ""


class NumbersBlock(Strict):
    kind: Literal["numbers"]
    run_id: str
    variables: Names
    dataset: str = "base"
    caption: Caption = ""


class SlidersBlock(Strict):
    kind: Literal["sliders"]
    run_id: str
    constants: Names
    variables: Names
    caption: Caption = ""


class MapBlock(Strict):
    kind: Literal["map"]
    run_id: str
    map: str
    dataset: str = "base"
    caption: Caption = ""


class DiagramBlock(Strict):
    kind: Literal["diagram"]
    run_id: str
    caption: Caption = ""


Block = Annotated[
    TextBlock | ChartBlock | NumbersBlock | SlidersBlock | MapBlock | DiagramBlock,
    Field(discriminator="kind"),
]


class StoryBody(Strict):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    description: Annotated[str, Field(max_length=2000)] = ""
    blocks: Annotated[list[Block], Field(max_length=100)]


class StorySummary(BaseModel):
    id: str
    title: str
    description: str
    blocks: int
    created_at: str
    updated_at: str


class Version(BaseModel):
    number: int
    created_at: str
    title: str
    format: Format


class VersionDetail(Version):
    source: str


class Equation(BaseModel):
    id: str
    label: str
    kind: str
    unit: str
    doc: str
    text: str
    latex: str


class Equations(BaseModel):
    equations: list[Equation]


class Run(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    model_id: str
    model_title: str
    kind: RunKind
    name: str
    status: RunStatus
    progress: float
    message: str
    error: str | None
    request: dict[str, Any]
    created_at: str
    started_at: str | None
    finished_at: str | None
    duration_ms: int | None


class Story(BaseModel):
    id: str
    title: str
    description: str
    blocks: list[Block]
    created_at: str
    updated_at: str
    runs: dict[str, Run]


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    version: str


class Readiness(BaseModel):
    ready: bool
    database: bool
    queue: Literal["local", "celery"]
    redis: bool | None
    documents: list[DocumentFormat]
