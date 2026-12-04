import argparse
import hashlib
import time

from lab_common import (
    WORKERS,
    append_record,
    machine_seed,
    resource_module,
    resource_snapshot,
    run_executor,
    sha256_value,
    timing_record,
)


MODULUS = (1 << 61) - 1
MASK = (1 << 64) - 1


def _is_prime(value):
    if value < 2:
        return False
    if value % 2 == 0:
        return value == 2
    divisor = 3
    while divisor * divisor <= value:
        if value % divisor == 0:
            return False
        divisor += 2
    return True


def proof_chunk(start, count, seed):
    checksum = 0
    for index in range(start, start + count):
        digest = hashlib.sha256(f"{seed}:{index}".encode("ascii")).digest()
        base = int.from_bytes(digest[:8], "big") % MODULUS
        result = pow(base, 65537, MODULUS)
        candidate = 10_000 + int.from_bytes(digest[8:10], "big") % 20_000
        prime = _is_prime(candidate)
        checksum = (checksum + result + candidate * prime) & MASK
    return checksum


def combine_checksums(parts):
    return sum(parts) & MASK


def calibrate(seed, target_seconds):
    units = 100_000
    for _ in range(8):
        started = time.perf_counter_ns()
        proof_chunk(0, units, seed)
        elapsed = (time.perf_counter_ns() - started) / 1e9
        if target_seconds * 0.9 <= elapsed <= target_seconds * 1.1:
            return units
        units = max(1, int(units * target_seconds / max(elapsed, 0.001)))
    raise RuntimeError("Unable to calibrate Task 1 to its target duration.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--units", type=int)
    args = parser.parse_args()
    if args.units is not None and args.units <= 0:
        parser.error("--units must be positive")

    seed = machine_seed()
    workers = (1, 2) if args.smoke else WORKERS
    trials = 1 if args.smoke else 3
    units = args.units or (
        500 if args.smoke else calibrate(seed, 780)
    )
    output_path = (
        "logs/smoke/task1.jsonl" if args.smoke else "logs/task1.jsonl"
    )
    baselines = []

    for trial in range(1, trials + 1):
        resource = resource_module()
        parent_before = resource_snapshot(resource)
        process_cpu_before = time.process_time_ns()
        run = run_executor(
            "thread", 1, [(proof_chunk, (0, units, seed))]
        )
        checksum = combine_checksums(run["outputs"])
        baseline = run["elapsed_ns"] / 1e9
        baselines.append(baseline)
        record = timing_record(
            "task1", "baseline", 1, trial, baseline, run["elapsed_ns"],
            sha256_value(checksum), run["worker_pids"], run["worker_metrics"],
            parent_before, resource, time.process_time_ns() - process_cpu_before,
            args.smoke, units=units,
        )
        append_record(output_path, record)
        print(f"task1 baseline trial={trial} T1={baseline:.3f}s")

    baseline_seconds = sum(baselines) / len(baselines)
    for mode in ("thread", "process"):
        for p in workers[1:]:
            for trial in range(1, trials + 1):
                calls = []
                for worker_id in range(p):
                    start = units * worker_id // p
                    end = units * (worker_id + 1) // p
                    calls.append((proof_chunk, (start, end - start, seed)))
                resource = resource_module()
                parent_before = resource_snapshot(resource)
                process_cpu_before = time.process_time_ns()
                run = run_executor(mode, p, calls)
                output_hash = sha256_value(combine_checksums(run["outputs"]))
                record = timing_record(
                    "task1", mode, p, trial, baseline_seconds,
                    run["elapsed_ns"], output_hash, run["worker_pids"],
                    run["worker_metrics"], parent_before, resource,
                    time.process_time_ns() - process_cpu_before, args.smoke,
                    units=units,
                )
                append_record(output_path, record)
                print(
                    f"task1 mode={mode} p={p} trial={trial} "
                    f"Tp={record['Tp_seconds']:.3f}s "
                    f"e={record['karp_flatt']:.4f}"
                )


if __name__ == "__main__":
    main()
