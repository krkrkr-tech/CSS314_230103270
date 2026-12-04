import argparse
import hashlib

from lab_common import (
    WORKERS,
    append_jsonl,
    build_record,
    calibrate,
    machine_seed,
    run_trial,
)


def generate_candidates(seed, count):
    candidates = []
    prefix = f"{seed:x}:"
    for index in range(count):
        value = hashlib.sha256(f"{prefix}{index}".encode("ascii")).hexdigest()
        if value.startswith("0"):
            candidates.append((value[:4], value))
    return candidates


def merge_and_hash(worker_candidates):
    merged = set()
    prefix_counts = {}
    for candidates in worker_candidates:
        merged.update(candidates)
        for prefix in {item[0] for item in candidates}:
            prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
    ordered = sorted(merged)
    digest = hashlib.sha256()
    for prefix, value in ordered:
        digest.update(prefix.encode("ascii"))
        digest.update(value.encode("ascii"))
    for prefix, worker_count in sorted(prefix_counts.items()):
        if worker_count > 1:
            digest.update(f"{prefix}:{worker_count}".encode("ascii"))
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--candidates", type=int)
    args = parser.parse_args()

    workers = (1, 2) if args.smoke else WORKERS
    trials = 1 if args.smoke else 2
    candidates = args.candidates
    if candidates is None:
        candidates = 2_000 if args.smoke else calibrate(
            generate_candidates, 20_000, 165, "task3-serial-dom"
        )
    if candidates <= 0:
        parser.error("--candidates must be a positive integer")

    baseline = None
    for p in workers:
        for trial_number in range(1, trials + 1):
            worker_args = [
                (machine_seed(worker_id, "task3-serial-dom"), candidates)
                for worker_id in range(p)
            ]
            result = run_trial(
                generate_candidates, worker_args, merge_and_hash
            )
            if p == 1 and baseline is None:
                baseline = result["phase_timings"]["Tp_ns"] / 1e9
            record = build_record(
                "task3",
                trial_number,
                p,
                p,
                result,
                baseline,
                args.smoke,
            )
            record.update(
                {
                    "candidates_per_worker": candidates,
                    "total_candidates": p * candidates,
                    "aggregation": "centralized set deduplication and sort",
                }
            )
            append_jsonl("logs/task3.jsonl", record)
            print(
                f"task3 p={p} trial={trial_number} "
                f"Tp={record['Tp_seconds']:.3f}s "
                f"alpha={record['alpha_p']:.4f} "
                f"sha256={record['output_sha256']}"
            )


if __name__ == "__main__":
    main()
