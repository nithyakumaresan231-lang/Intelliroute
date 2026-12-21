"""Read-only loader for saved Phase 8 benchmark JSON reports."""

import json
from pathlib import Path
import re
from typing import Any, Literal

from app.core.exceptions import BadRequestError, NotFoundError
from app.core.logging import get_logger
from app.schemas.benchmarks import (
    BenchmarkLatestResponse,
    BenchmarkRunListResponse,
    BenchmarkRunSummarySchema,
    BenchmarkSummaryMetricsSchema,
)

logger = get_logger(__name__)

_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class BenchmarkReportService:
    """Reads actual completed JSON benchmark reports without fabricating history."""

    def __init__(self, reports_dir: Path) -> None:
        self._reports_dir = reports_dir

    def _iter_valid_reports(self) -> list[dict[str, Any]]:
        if not self._reports_dir.exists() or not self._reports_dir.is_dir():
            return []

        reports: list[dict[str, Any]] = []
        for path in self._reports_dir.glob("*.json"):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning(
                    "Skipping unreadable benchmark report file",
                    extra={"file_name": path.name, "error_type": type(exc).__name__},
                )
                continue
            if not isinstance(raw, dict) or not isinstance(raw.get("run_id"), str):
                continue
            reports.append(raw)

        reports.sort(key=lambda r: str(r.get("generated_at", "")), reverse=True)
        return reports

    @staticmethod
    def _derive_execution_status(
        reports: list[dict[str, Any]],
    ) -> Literal["completed", "partial", "failed", "no_runs"]:
        if not reports:
            return "no_runs"
        latest_status = reports[0].get("status")
        if latest_status in {"completed", "partial", "failed"}:
            return latest_status
        return "completed"

    def list_runs(self) -> BenchmarkRunListResponse:
        """List saved benchmark runs sorted newest-first."""
        reports = self._iter_valid_reports()
        items: list[BenchmarkRunSummarySchema] = []
        for r in reports:
            raw_summary = r.get("summary") if isinstance(r.get("summary"), dict) else {}
            target_cfg = r.get("target_config") if isinstance(r.get("target_config"), dict) else {}
            status_val = r.get("status")
            if status_val not in {"completed", "partial", "failed"}:
                status_val = "completed"
            items.append(
                BenchmarkRunSummarySchema(
                    run_id=str(r["run_id"]),
                    generated_at=str(r.get("generated_at", "")),
                    suite_name=str(r.get("suite_name", "unknown")),
                    mode=str(r.get("mode", "unknown")),
                    status=status_val,
                    target_url=str(target_cfg.get("target_base_url", "")),
                    model=str(target_cfg.get("model", "")),
                    summary=BenchmarkSummaryMetricsSchema.model_validate(raw_summary),
                )
            )
        return BenchmarkRunListResponse(
            execution_status=self._derive_execution_status(reports),
            total=len(items),
            items=items,
        )

    def get_latest(self) -> BenchmarkLatestResponse:
        """Return the latest completed report, or execution_status='no_runs' if none exist."""
        reports = self._iter_valid_reports()
        if not reports:
            return BenchmarkLatestResponse(execution_status="no_runs", report=None)
        return BenchmarkLatestResponse(
            execution_status=self._derive_execution_status(reports),
            report=reports[0],
        )

    def get_run(self, run_id: str) -> dict[str, Any]:
        """Return full JSON report for a specific validated run_id."""
        if not _SAFE_RUN_ID.match(run_id):
            raise BadRequestError("Invalid benchmark run_id format.")

        base = self._reports_dir.resolve()
        candidate = (base / f"{run_id}.json").resolve()
        if candidate.parent != base:
            raise BadRequestError("Invalid benchmark run_id path.")

        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError) as exc:
                raise NotFoundError(f"Benchmark report '{run_id}' could not be parsed.") from exc

        for report in self._iter_valid_reports():
            if report.get("run_id") == run_id:
                return report

        raise NotFoundError(
            f"Benchmark run '{run_id}' was not found.",
            details={"run_id": run_id},
        )
