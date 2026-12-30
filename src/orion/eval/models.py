"""Data models and failure causes for the evaluation suite."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

FailureCause = Literal[
    "wrong_file",
    "malformed_patch",
    "bad_fix",
    "timeout",
    "model_unavailable",
    "error",
]

EvalConfigName = Literal[
    "model_single_shot",
    "orion_no_recovery",
    "orion_with_recovery",
]


@dataclass(frozen=True)
class EvalTrialResult:
    """Outcome of a single trial for a task under a specific configuration."""

    task_id: str
    category: str
    trial_index: int
    config_name: str
    status: Literal["passed", "failed"]
    failure_cause: FailureCause | None
    failure_evidence: str
    model_calls: int
    input_tokens: int
    output_tokens: int
    latency_ms: float
    cost_usd: float
    diff: str
    retries_used: int
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ConfigSummary:
    """Aggregate statistics for an evaluation configuration."""

    config_name: str
    total_trials: int = 0
    passed_trials: int = 0
    pass_rate_pct: float = 0.0
    failure_counts: dict[str, int] = field(default_factory=dict)
    total_model_calls: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    avg_latency_ms: float = 0.0

    def compute_aggregates(self, results: list[EvalTrialResult]) -> None:
        self.total_trials = len(results)
        self.passed_trials = sum(1 for r in results if r.status == "passed")
        self.pass_rate_pct = (
            round((self.passed_trials / self.total_trials) * 100.0, 2)
            if self.total_trials > 0
            else 0.0
        )
        self.failure_counts = {}
        for r in results:
            if r.status == "failed" and r.failure_cause:
                self.failure_counts[r.failure_cause] = (
                    self.failure_counts.get(r.failure_cause, 0) + 1
                )
        self.total_model_calls = sum(r.model_calls for r in results)
        self.total_tokens = sum(r.input_tokens + r.output_tokens for r in results)
        self.total_cost_usd = round(sum(r.cost_usd for r in results), 6)
        latencies = [r.latency_ms for r in results if r.latency_ms > 0]
        self.avg_latency_ms = round(sum(latencies) / len(latencies), 1) if latencies else 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvalSuiteReport:
    """Complete evaluation report covering all configurations and trials."""

    timestamp: str
    commit_hash: str
    model_name: str
    provider_name: str
    base_url: str | None
    task_count: int
    trials_per_task: int
    configs: dict[str, ConfigSummary] = field(default_factory=dict)
    trials: list[EvalTrialResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "commit_hash": self.commit_hash,
            "model_name": self.model_name,
            "provider_name": self.provider_name,
            "base_url": self.base_url,
            "task_count": self.task_count,
            "trials_per_task": self.trials_per_task,
            "configs": {k: v.to_dict() for k, v in self.configs.items()},
            "trial_count": len(self.trials),
        }
