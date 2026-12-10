"""Per-stage timing of real authoring runs (calls, seconds, tokens)."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

__all__ = ["stage_report", "render_report", "main"]


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _between(start: Any, end: Any) -> float:
    """Seconds between two ISO timestamps, or 0 when either is unusable."""
    try:
        first = datetime.fromisoformat(str(start))
        last = datetime.fromisoformat(str(end))
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, (last - first).total_seconds())


def stage_report(kap_path: str | Path) -> dict[str, dict[str, float]]:
    """Aggregate one project's recorded stages: calls, seconds, tokens."""
    root = Path(str(kap_path) + ".content")
    stages: dict[str, dict[str, float]] = {}
    for path in sorted((root / "authoring").glob("*.json")):
        if path.name.endswith(".payments.json"):
            continue
        state = _read(path)
        for row in state.get("stageTrace") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("stage") or "?")
            item = stages.setdefault(name, {"calls": 0, "seconds": 0.0, "tokens": 0})
            item["calls"] += 1
            item["seconds"] += float(row.get("seconds") or 0.0)
            item["tokens"] += int(row.get("actual") or 0)
    if stages:
        return stages
    # No stage trace (an older checkpoint): fall back to the ledger timings.
    for path in sorted((root / "batches").glob("*.json")):
        batch = _read(path)
        entries = ((batch.get("ledger") or {}).get("entries") or {}).values()
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("settledAt"):
                continue
            name = str(entry.get("stage") or "?")
            item = stages.setdefault(name, {"calls": 0, "seconds": 0.0, "tokens": 0})
            item["calls"] += 1
            item["tokens"] += int(entry.get("actual") or 0)
            item["seconds"] += _between(entry.get("createdAt"), entry.get("settledAt"))
    return stages


def render_report(stages: dict[str, dict[str, float]]) -> str:
    if not stages:
        return "no recorded stages"
    total_seconds = sum(item["seconds"] for item in stages.values()) or 1.0
    total_tokens = sum(item["tokens"] for item in stages.values()) or 1
    lines = [f"{'stage':<16}{'calls':>7}{'seconds':>10}{'time %':>9}{'tokens':>12}{'tok %':>8}"]
    for name, item in sorted(stages.items(), key=lambda kv: -kv[1]["seconds"]):
        lines.append(
            f"{name:<16}{int(item['calls']):>7}{item['seconds']:>10.2f}"
            f"{100 * item['seconds'] / total_seconds:>9.1f}{int(item['tokens']):>12}"
            f"{100 * item['tokens'] / total_tokens:>8.1f}"
        )
    lines.append(
        f"{'TOTAL':<16}{sum(int(i['calls']) for i in stages.values()):>7}"
        f"{total_seconds:>10.2f}{' ':>9}"
        f"{sum(int(i['tokens']) for i in stages.values()):>12}"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: ka-content-stages <path/to/project.kap>")
        return 2
    print(render_report(stage_report(args[0])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())