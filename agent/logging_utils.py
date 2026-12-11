import json
import os
import time
from pathlib import Path

RESULTS_DIR = Path(os.environ.get("EVAL_RESULTS_DIR", "./eval/results"))
RESULTS_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = RESULTS_DIR / "events.jsonl"


def log_event(turn_id: str, event: str, **fields) -> dict:
    now = time.time()
    record = {
        "turn_id": turn_id,
        "event": event,
        "timestamp": now,
        "ts": now,
        **fields,
    }
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    return record