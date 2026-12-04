import argparse
import multiprocessing
import os
import time
from multiprocessing import shared_memory

from lab_common import (
    WORKERS,
    append_record,
    machine_seed,
    read_lines,
    resource_module,
    resource_snapshot,
    sha256_value,
    timing_record,
)
from task2_ipc import STEPS, calibrate, initial_grid


def _shared_stencil_worker(worker_id, p, size, steps, first_name, second_name,
                           barrier, result_queue):
    resource = resource_module()
    before = resource_snapshot(resource)
    wall_started = time.perf_counter_ns()
    cpu_started = time.process_time_ns()
    first = shared_memory.SharedMemory(name=first_name)
    second = shared_memory.SharedMemory(name=second_name)
    source = first.buf
    destination = second.buf
    start = size * worker_id // p
    end = size * (worker_id + 1) // p

    try:
        for _ in range(steps):
            for index in range(start, end):
                if index == 0 or index == size - 1:
                    destination[index] = source[index]
                else:
                    destination[index] = (
                        source[index - 1] + 2 * source[index]
                        + source[index + 1]
                    ) // 4
            barrier.wait(timeout=600)
            source, destination = destination, source
    finally:
        elapsed_ns = time.perf_counter_ns() - wall_started
        process_time_ns = time.process_time_ns() - cpu_started
        after = resource_snapshot(resource)
        result_queue.put(
            {
                "pid": os.getpid(),
                "wall_ns": elapsed_ns,
                "process_time_ns": process_time_ns,
                "user_seconds": after["user_seconds"] - before["user_seconds"],
                "system_seconds": after["system_seconds"] - before["system_seconds"],
                "max_rss": after["max_rss"],
                "max_rss_unit": after["max_rss_unit"],
                "voluntary_context_switches": (
                    after["voluntary_context_switches"]
                    - before["voluntary_context_switches"]
                ),
                "involuntary_context_switches": (
                    after["involuntary_context_switches"]
                    - before["involuntary_context_switches"]
                ),
            }
        )
        del source, destination
        first.close()
        second.close()


def run_shared_stencil(size, steps, p, seed):
    resource = resource_module()
    parent_before = resource_snapshot(resource)
    parent_cpu_before = time.process_time_ns()
    started = time.perf_counter_ns()
    initial = initial_grid(size, seed)
    first = shared_memory.SharedMemory(create=True, size=size)
    second = shared_memory.SharedMemory(create=True, size=size)
    first.buf[:] = initial
    second.buf[:] = initial
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(p)
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_shared_stencil_worker,
            args=(
                worker_id, p, size, steps, first.name, second.name,
                barrier, result_queue,
            ),
        )
        for worker_id in range(p)
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=600)
        if any(process.is_alive() for process in processes):
            raise RuntimeError("SharedMemory stencil worker timed out.")
        failures = [
            process.exitcode for process in processes if process.exitcode != 0
        ]
        if failures:
            raise RuntimeError(f"SharedMemory worker failures: {failures}")
        worker_metrics = [result_queue.get(timeout=30) for _ in processes]
        final_buffer = first if steps % 2 == 0 else second
        state = bytes(final_buffer.buf[:size])
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            if process.pid is not None:
                process.join()
        result_queue.close()
        result_queue.join_thread()
        first.close()
        second.close()
        first.unlink()
        second.unlink()

    elapsed_ns = time.perf_counter_ns() - started
    return {
        "state": state,
        "elapsed_ns": elapsed_ns,
        "process_time_ns": time.process_time_ns() - parent_cpu_before,
        "worker_pids": sorted(item["pid"] for item in worker_metrics),
        "worker_metrics": worker_metrics,
        "parent_before": parent_before,
        "resource": resource,
    }


def task2_size():
    path = "logs/task2.jsonl"
    if not os.path.isfile(path):
        return None
    records = read_lines(path)
    sizes = {record.get("domain_size") for record in records if record.get("task") == "task2"}
    if len(sizes) > 1:
        raise RuntimeError("Task 2 log contains inconsistent domain sizes.")
    return next(iter(sizes), None)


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
    size = args.size or task2_size() or (
        256 if args.smoke else calibrate(seed, 300)
    )
    records = []
    baselines = []

    for p in workers:
        for trial in range(1, trials + 1):
            run = run_shared_stencil(size, steps, p, seed)
            if p == 1:
                baselines.append(run["elapsed_ns"] / 1e9)
            records.append(
                (
                    p,
                    trial,
                    run,
                    sha256_value(run["state"]),
                )
            )
            print(
                f"task3 p={p} trial={trial} "
                f"Tp={run['elapsed_ns'] / 1e9:.3f}s "
                f"sha256={records[-1][3]}"
            )

    baseline = sum(baselines) / len(baselines)
    for p, trial, run, output_hash in records:
        record = timing_record(
            "task3", "shared_memory_barrier", p, trial, baseline,
            run["elapsed_ns"], output_hash, run["worker_pids"],
            run["worker_metrics"], run["parent_before"], run["resource"],
            run["process_time_ns"], args.smoke, domain_size=size, steps=steps,
        )
        path = "logs/smoke/task3.jsonl" if args.smoke else "logs/task3.jsonl"
        append_record(path, record)


if __name__ == "__main__":
    main()
