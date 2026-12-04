import argparse
import multiprocessing
import time

from lab_common import (
    WORKERS,
    aggregate_worker_metrics,
    append_record,
    machine_seed,
    resource_module,
    resource_snapshot,
    sha256_value,
    timing_record,
)


STEPS = 500


def initial_grid(size, seed):
    return bytearray(
        (index * 37 + (seed >> (index % 32)) + 19) & 0xFF
        for index in range(size)
    )


def stencil_piece(start, end, packed_context, context_start, total_size):
    result = bytearray(end - start)
    for index in range(start, end):
        if index == 0 or index == total_size - 1:
            value = packed_context[index - context_start]
        else:
            local = index - context_start
            value = (
                packed_context[local - 1]
                + 2 * packed_context[local]
                + packed_context[local + 1]
            ) // 4
        result[index - start] = value
    return start, bytes(result)


def serial_stencil(size, steps, seed):
    state = initial_grid(size, seed)
    for _ in range(steps):
        _, updated = stencil_piece(0, size, bytes(state), 0, size)
        state = bytearray(updated)
    return bytes(state)


def calibrate(seed, target_seconds):
    size = 10_000
    for _ in range(8):
        started = time.perf_counter_ns()
        serial_stencil(size, STEPS, seed)
        elapsed = (time.perf_counter_ns() - started) / 1e9
        if target_seconds * 0.9 <= elapsed <= target_seconds * 1.1:
            return size
        size = max(3, int(size * target_seconds / max(elapsed, 0.001)))
    raise RuntimeError("Unable to calibrate Task 2 stencil size.")


def run_ipc_stencil(size, steps, p, seed):
    resource = resource_module()
    parent_before = resource_snapshot(resource)
    process_cpu_before = time.process_time_ns()
    started = time.perf_counter_ns()
    context = multiprocessing.get_context("spawn")
    pool = context.Pool(processes=p)
    worker_metrics = []
    try:
        state = initial_grid(size, seed)
        for _ in range(steps):
            source = bytes(state)
            calls = []
            for worker_id in range(p):
                start = size * worker_id // p
                end = size * (worker_id + 1) // p
                context_start = max(0, start - 1)
                context_end = min(size, end + 1)
                packed = source[context_start:context_end]
                calls.append(
                    (
                        stencil_piece,
                        (start, end, packed, context_start, size),
                    )
                )
            measured = pool.map(_measure, calls, chunksize=1)
            next_state = bytearray(size)
            for (chunk_start, chunk), metrics in measured:
                next_state[chunk_start : chunk_start + len(chunk)] = chunk
                worker_metrics.append(metrics)
            state = next_state
    except BaseException:
        pool.terminate()
        pool.join()
        raise
    else:
        pool.close()
        pool.join()

    elapsed_ns = time.perf_counter_ns() - started
    process_time_ns = time.process_time_ns() - process_cpu_before
    aggregated = aggregate_worker_metrics(worker_metrics)
    return {
        "state": bytes(state),
        "elapsed_ns": elapsed_ns,
        "process_time_ns": process_time_ns,
        "parent_before": parent_before,
        "resource": resource,
        "worker_metrics": aggregated,
        "worker_pids": sorted({item["pid"] for item in aggregated}),
    }


def _measure(call):
    from lab_common import measure_call

    return measure_call(call)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--size", type=int)
    args = parser.parse_args()
    if args.size is not None and args.size < 3:
        parser.error("--size must be at least 3")

    seed = machine_seed()
    workers = (1, 2) if args.smoke else WORKERS
    trials = 1 if args.smoke else 3
    steps = 8 if args.smoke else STEPS
    size = args.size or (256 if args.smoke else calibrate(seed, 300))
    baselines = []
    completed = []

    for p in workers:
        for trial in range(1, trials + 1):
            run = run_ipc_stencil(size, steps, p, seed)
            if p == 1:
                baselines.append(run["elapsed_ns"] / 1e9)
            completed.append((p, trial, run, sha256_value(run["state"])))
            print(
                f"task2 p={p} trial={trial} "
                f"Tp={run['elapsed_ns'] / 1e9:.3f}s "
                f"sha256={completed[-1][3]}"
            )

    baseline = sum(baselines) / len(baselines)
    output_path = (
        "logs/smoke/task2.jsonl" if args.smoke else "logs/task2.jsonl"
    )
    for p, trial, run, output_hash in completed:
        record = timing_record(
            "task2", "pool_ipc", p, trial, baseline, run["elapsed_ns"],
            output_hash, run["worker_pids"], run["worker_metrics"],
            run["parent_before"], run["resource"], run["process_time_ns"],
            args.smoke, domain_size=size, steps=steps,
        )
        append_record(output_path, record)


if __name__ == "__main__":
    main()
