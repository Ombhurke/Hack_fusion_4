"""B06 Response Coverage & Local Failure package."""

from app.features.v4_coverage.service import CoverageEvaluationResult, compute_coverage_snapshot

__all__ = ["CoverageEvaluationResult", "compute_coverage_snapshot"]
