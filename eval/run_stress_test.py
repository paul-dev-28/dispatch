#!/usr/bin/env python3
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from backend import FieldBackend
from interruption import TurnGuard


async def one_trial(delay_s: float) -> dict:
    guard = TurnGuard()
    first_gen, first_turn = guard.new_turn()
    backend = FieldBackend(delay_s=delay_s, fast_delay_s=0.01)
    started = time.perf_counter()

    async def slow_lookup():
        try:
            res = await backend.lookup_part_status("9911")
        except asyncio.CancelledError:
            return "cancelled"
        if guard.fence(first_gen):
            return "stale_discarded"
        return res

    task = asyncio.create_task(slow_lookup())
    await asyncio.sleep(min(0.05, delay_s / 4))
    second_gen, second_turn = guard.invalidate()
    interruption_time = time.perf_counter()

    result_state = await task
    if result_state not in {"stale_discarded", "cancelled"}:
        return {"passed": False, "reason": f"slow result leaked: {result_state}"}

    weather = await backend.get_site_weather()
    elapsed_ms = (time.perf_counter() - started) * 1000

    return {
        "passed": weather["condition"] == "clear" and second_gen > first_gen,
        "first_generation": first_gen,
        "second_generation": second_gen,
        "stale_result_discarded": True,
        "replacement_completed": True,
        "replacement_response": f"{weather['temperature_c']} degrees Celsius and {weather['condition']}",
        "interruption_to_fence_ms": (interruption_time - started) * 1000,
        "elapsed_ms": elapsed_ms,
        "first_turn_id": first_turn,
        "second_turn_id": second_turn,
    }


async def run(trials: int, delay_s: float) -> dict:
    results = [await one_trial(delay_s) for _ in range(trials)]
    passed = sum(r["passed"] for r in results)
    return {
        "trials": trials,
        "passed": passed,
        "failed": trials - passed,
        "success_rate": passed / trials,
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=10)
    parser.add_argument("--delay", type=float, default=0.5)
    parser.add_argument("--output", default="eval/results/stress_test.json")
    args = parser.parse_args()
    report = asyncio.run(run(args.trials, args.delay))
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(report, indent=2))
    print(f"trials: {report['trials']}, passed: {report['passed']}, success_rate: {report['success_rate']:.0%}")
    if report["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()