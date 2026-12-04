import argparse
import math
import random

from lab_common import (
    WORKERS,
    append_jsonl,
    build_record,
    calibrate,
    digest_json,
    machine_seed,
    run_trial,
)


def integrate(seed, samples):
    rng = random.Random(seed)
    total = 0.0
    step_size = 1.0 / 16
    noise = math.sqrt(step_size)
    for index in range(samples):
        position = 0.0
        action = 0.0
        for _ in range(16):
            position += rng.gauss(0.0, noise)
            action += position * position * step_size
        total += math.exp(-action)
    return total / samples


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--samples", type=int)
    args = parser.parse_args()

    workers = (1, 2) if args.smoke else WORKERS
    trials = 1 if args.smoke else 3
    samples = args.samples
    if samples is None:
        samples = 10_000 if args.smoke else calibrate(
            integrate, 50_000, 205, "task1-mc"
        )
    if samples <= 0:
        parser.error("--samples must be a positive integer")

    baseline = None
    for p in workers:
        for trial_number in range(1, trials + 1):
            worker_args = [
                (machine_seed(worker_id, "task1-mc"), samples)
                for worker_id in range(p)
            ]
            result = run_trial(integrate, worker_args, digest_json)
            if p == 1 and baseline is None:
                baseline = result["phase_timings"]["Tp_ns"] / 1e9
            record = build_record(
                "task1",
                trial_number,
                p,
                p,
                result,
                baseline,
                args.smoke,
            )
            record.update({"samples_per_worker": samples, "method": "MC"})
            append_jsonl("logs/task1.jsonl", record)
            print(
                f"task1 p={p} trial={trial_number} "
                f"Tp={record['Tp_seconds']:.3f}s "
                f"sha256={record['output_sha256']}"
            )


if __name__ == "__main__":
    main()
