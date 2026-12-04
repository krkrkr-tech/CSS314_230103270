import argparse
import hashlib
import multiprocessing
import time

from lab_common import (
    aggregate_worker_metrics,
    append_record,
    machine_seed,
    resource_module,
    resource_snapshot,
    sha256_value,
    timing_record,
)


MASK = (1 << 64) - 1


def item_cost(index, seed, total_count):
    digest = hashlib.sha256(f"{seed}:{index}".encode("ascii")).digest()
    if index < 3 * total_count // 4:
        return 1 + digest[1] % 8
    u = (digest[0] + 1) / 256
    return min(4096, max(1, int(1 / (u ** 1.5))))


def compute_item(index, seed, total_count):
    digest = hashlib.sha256(f"{seed}:{index}".encode("ascii")).digest()
    state = int.from_bytes(digest[:8], "big")
    for step in range(item_cost(index, seed, total_count)):
        state = (state * 6364136223846793005 + step + 1442695040888963407) & MASK
    return index, state


def static_block(start, end, seed, total_count):
    return [
        compute_item(index, seed, total_count)
        for index in range(start, end)
    ]


def calibrate(seed, target_seconds):
    count = 10_000
    for _ in range(8):
        started = time.perf_counter_ns()
        for index in range(count):
            compute_item(index, seed, count)
        elapsed = (time.perf_counter_ns() - started) / 1e9
        if target_seconds * 0.9 <= elapsed <= target_seconds * 1.1:
            return count
        count = max(1, int(count * target_seconds / max(elapsed, 0.001)))
    raise RuntimeError("Unable to calibrate Task 4 workload size.")


def _measure(call):
    from lab_common import measure_call

    return measure_call(call)


def run_schedule(count, p, seed, schedule):
    resource = resource_module()
    parent_before = resource_snapshot(resource)
    parent_cpu_before = time.process_time_ns()
    started = time.perf_counter_ns()
    context = multiprocessing.get_context("spawn")
    pool = context.Pool(processes=p)

    if schedule == "static":
        calls = []
        for worker_id in range(p):
            start = count * worker_id // p
            end = count * (worker_id + 1) // p
            calls.append((static_block, (start, end, seed, count)))
        map_chunksize = 1
    else:
        calls = [
            (compute_item, (index, seed, count))
            for index in range(count)
        ]
        map_chunksize = (
            1 if schedule == "fine"
            else max(1, count // (8 * p))
        )

    try:
        measured = pool.map(_measure, calls, chunksize=map_chunksize)
    except BaseException:
        pool.terminate()
        pool.join()
        raise
    else:
        pool.close()
        pool.join()

    elapsed_ns = time.perf_counter_ns() - started
    process_time_ns = time.process_time_ns() - parent_cpu_before
    outputs = []
    metrics = []
    for output, worker_metric in measured:
        if schedule == "static":
            outputs.extend(output)
        else:
            outputs.append(output)
        metrics.append(worker_metric)
    outputs.sort(key=lambda item: item[0])
    aggregated = aggregate_worker_metrics(metrics)
    return {
        "output_hash": sha256_value(outputs),
        "elapsed_ns": elapsed_ns,
        "process_time_ns": process_time_ns,
        "parent_before": parent_before,
        "resource": resource,
        "worker_metrics": aggregated,
        "worker_pids": sorted({item["pid"] for item in aggregated}),
        "map_chunksize": map_chunksize,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--items", type=int)
    args = parser.parse_args()
    if args.items is not None and args.items <= 0:
        parser.error("--items must be positive")

    seed = machine_seed()
    count = args.items or (64 if args.smoke else calibrate(seed, 240))
    repetitions = 1 if args.smoke else 2
    worker_sweeps = ((4,) if args.smoke else (4, 8))
    records = []
    baselines = []

    for trial in range(1, repetitions + 1):
        run = run_schedule(count, 1, seed, "static")
        baselines.append(run["elapsed_ns"] / 1e9)
        records.append((1, "static", trial, run))
        print(
            f"task4 p=1 schedule=static trial={trial} "
            f"Tp={run['elapsed_ns'] / 1e9:.3f}s"
        )

    schedules = ("static", "medium", "fine")
    for p in worker_sweeps:
        for schedule in schedules:
            for trial in range(1, repetitions + 1):
                run = run_schedule(count, p, seed, schedule)
                records.append((p, schedule, trial, run))
                print(
                    f"task4 p={p} schedule={schedule} trial={trial} "
                    f"Tp={run['elapsed_ns'] / 1e9:.3f}s "
                    f"e={(1 / (sum(baselines) / len(baselines)) * run['elapsed_ns'] / 1e9 - 1 / p) / (1 - 1 / p):.4f}"
                )

    baseline = sum(baselines) / len(baselines)
    for p, schedule, trial, run in records:
        record = timing_record(
            "task4", schedule, p, trial, baseline, run["elapsed_ns"],
            run["output_hash"], run["worker_pids"], run["worker_metrics"],
            run["parent_before"], run["resource"], run["process_time_ns"],
            args.smoke, item_count=count, map_chunksize=run["map_chunksize"],
        )
        path = "logs/smoke/task4.jsonl" if args.smoke else "logs/task4.jsonl"
        append_record(path, record)


if __name__ == "__main__":
    main()
