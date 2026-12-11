#!/usr/bin/env python3
import argparse
import json
import math
from pathlib import Path


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    x = (len(values) - 1) * p / 100
    lo, hi = math.floor(x), math.ceil(x)
    return values[lo] if lo == hi else values[lo] + (values[hi] - values[lo]) * (x - lo)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", required=True)
    parser.add_argument("--output", default="eval/results/live_stress_summary.json")
    args = parser.parse_args()

    events = sorted(
        [json.loads(line) for line in Path(args.events).read_text().splitlines() if line.strip()],
        key=lambda e: e.get("timestamp", 0),
    )

    interruptions = [e for e in events if e.get("event") == "barge_in_detected"]
    stops = [e for e in events if e.get("event") == "client_playback_stopped" and e.get("timestamp") is not None]
    stop_latencies = []

    for interruption in interruptions:
        t = interruption.get("timestamp")
        following = [s for s in stops if s["timestamp"] >= t and s["timestamp"] - t <= 3.0]
        if following:
            stop_latencies.append((following[0]["timestamp"] - t) * 1000)

    result = {
        "interruption_events": len(interruptions),
        "stale_results_discarded": sum(e.get("event") == "stale_result_discarded" for e in events),
        "recovery_success_events": sum(e.get("event") == "recovery_success" for e in events),
        "interruption_to_client_stop_ms": {
            "n": len(stop_latencies),
            "p50": percentile(stop_latencies, 50),
            "p95": percentile(stop_latencies, 95),
        },
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()