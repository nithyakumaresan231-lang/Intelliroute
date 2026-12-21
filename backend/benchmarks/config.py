"""Configuration for reproducible IntelliRoute benchmarks."""

from pathlib import Path

from pydantic import BaseModel, Field


def default_reports_dir() -> Path:
    """Resolve the dedicated benchmark reports directory outside request logs."""
    # <repo_root>/benchmarks/reports when running from <repo_root>/backend
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / "benchmarks" / "reports"


class BenchmarkConfig(BaseModel):
    """Bounded, reproducible benchmark execution parameters."""

    target_base_url: str = Field(default="http://localhost:8000/api/v1")
    model: str = Field(default="llama3.2:1b")
    routing_model: str = Field(default="auto")
    prompt_text: str = Field(
        default="Reply in one concise sentence explaining adaptive LLM routing."
    )
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=24, ge=1, le=512)
    request_timeout_seconds: float = Field(default=60.0, gt=0.5, le=300.0)

    # Laptop-safe default workload sizes
    latency_requests: int = Field(default=3, ge=1, le=100)
    throughput_requests: int = Field(default=4, ge=1, le=200)
    throughput_concurrency: int = Field(default=2, ge=1, le=32)
    concurrency_levels: list[int] = Field(default_factory=lambda: [1, 2, 4])
    concurrency_requests_per_level: int | None = Field(default=None, ge=1, le=100)

    resource_sample_interval_seconds: float = Field(default=0.4, ge=0.1, le=10.0)
    idle_sample_duration_seconds: float = Field(default=1.2, ge=0.2, le=10.0)
    include_docker_stats: bool = True
    enable_nvidia_smi: bool = True

    output_dir: Path = Field(default_factory=default_reports_dir)
