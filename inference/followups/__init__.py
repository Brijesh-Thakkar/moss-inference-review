"""Follow-up investigations. Shared spend cap across all items (default $0.10)."""

import json

from ..common import RESULTS_DIR

SUBDIR = "followups"
TOTAL_CAP = 0.10


def remaining_budget(cap: float = TOTAL_CAP) -> float:
    """cap minus est. spend already recorded by any follow-up run's summary line."""
    spent = 0.0
    d = RESULTS_DIR / SUBDIR
    for f in d.glob("*.jsonl") if d.exists() else []:
        for line in f.open(encoding="utf-8"):
            if '"kind": "summary"' in line:
                spent += json.loads(line).get("est_spend_usd") or 0.0
    return max(cap - spent, 0.0)
