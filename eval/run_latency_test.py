#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", default="eval/results/events.jsonl")
    parser.add_argument("--utterances", default="eval/fixtures/latency_utterances.json")
    parser.add_argument("--label", default="warm")
    parser.add_argument("--output", default="eval/results/latency_summary.json")
    args = parser.parse_args()

    utterances = json.loads(Path(args.utterances).read_text())
    lines = [json.loads(x) for x in Path(args.events).read_text().splitlines() if x.strip()]
    turns = {}
    for event in lines:
        if event.get("turn_id"):
            turns.setdefault(event["turn_id"], set()).add(event.get("event"))

    required = {"stt_finalize", "llm_first_token", "tts_first_byte", "client_playback_started"}
    complete = [tid for tid, evs in turns.items() if required <= evs]
    print(f"fixture_utterances: {len(utterances)}, captured_turns: {len(turns)}, complete_turns: {len(complete)}")

    if len(complete) < len(utterances):
        raise SystemExit(f"Only {len(complete)}/{len(utterances)} complete turns observed.")

    cmd = [
        sys.executable,
        str(Path(__file__).with_name("analyze_latency.py")),
        "--events", args.events,
        "--label", args.label,
        "--output", args.output,
    ]
    raise SystemExit(subprocess.call(cmd))


if __name__ == "__main__":
    main()