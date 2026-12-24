"""Exceptions raised by the engine. Every message is written for the modeller."""

from __future__ import annotations

from dataclasses import dataclass


class StockflowError(Exception):
    """Base class for all errors the engine raises on purpose."""


@dataclass(frozen=True, slots=True)
class Issue:
    """One problem at a location in the model document, such as ``flows.births``."""

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


class ModelError(StockflowError):
    """The model document is invalid. Carries every issue found, not only the first."""

    def __init__(self, issues: list[Issue]) -> None:
        self.issues = issues
        super().__init__("\n".join(str(issue) for issue in issues))


class ExpressionError(StockflowError):
    """An equation cannot be parsed or uses something unsupported."""


class SimulationError(StockflowError):
    """The model is valid but its numbers failed while running."""


class Cancelled(StockflowError):
    """Raised by a progress callback to stop a computation."""
