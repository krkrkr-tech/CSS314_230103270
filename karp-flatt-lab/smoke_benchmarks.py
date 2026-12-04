import hashlib
import json
import multiprocessing
import os
import platform
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing import shared_memory

import task1_gil
import task2_ipc
import task4_granularity
from lab_common import machine_seed


def hash_output(value):
    if isinstance(value, bytes):
        data = value
    else:
        data = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
    return hashlib.sha256(data).hexdigest()


def measured_run(name, function):
    wall_started = time.perf_counter_ns()
    cpu_started = time.process_time_ns()
    output = function()
    return {
        "name": name,
        "wall_ns": time.perf_counter_ns() - wall_started,
        "process_time_ns": time.process_time_ns() - cpu_started,
        "output_sha256": hash_output(output),
        "output": output,
    }


def invoke(call):
    function, args = call
    return function(*args)


def task1_runs(seed):
    units = 64
    baseline = task1_gil.proof_chunk(0, units, seed)
    runs = []
    for mode, executor_type in (
        ("thread", ThreadPoolExecutor),
        ("process", ProcessPoolExecutor),
    ):
        def execute():
            calls = [
                (
                    task1_gil.proof_chunk,
                    (units * worker // 2, units // 2, seed),
                )
                for worker in range(2)
            ]
            with executor_type(max_workers=2) as executor:
                parts = list(executor.map(invoke, calls))
            result = task1_gil.combine_checksums(parts)
            if result != baseline:
                raise RuntimeError(
                    f"Task 1 {mode} result differs from the serial reference."
                )
            return result

        runs.append(measured_run(f"task1_{mode}_p2", execute))
    return runs, hash_output(baseline)


def ipc_stencil(size, steps, seed):
    state = task2_ipc.initial_grid(size, seed)
    context = multiprocessing.get_context("spawn")
    with context.Pool(processes=2) as pool:
        for _ in range(steps):
            source = bytes(state)
            calls = []
            for worker in range(2):
                start = size * worker // 2
                end = size * (worker + 1) // 2
                context_start = max(0, start - 1)
                context_end = min(size, end + 1)
                calls.append(
                    (
                        start,
                        end,
                        source[context_start:context_end],
                        context_start,
                        size,
                    )
                )
            chunks = pool.starmap(task2_ipc.stencil_piece, calls)
            updated = bytearray(size)
            for start, chunk in chunks:
                updated[start : start + len(chunk)] = chunk
            state = updated
    return bytes(state)


def shared_stencil_threaded(size, steps, seed):
    state = task2_ipc.initial_grid(size, seed)
    first = shared_memory.SharedMemory(create=True, size=size)
    second = shared_memory.SharedMemory(create=True, size=size)
    first.buf[:] = state
    second.buf[:] = state
    barrier = threading.Barrier(2)

    def worker(worker_id):
        source = first.buf
        destination = second.buf
        start = size * worker_id // 2
        end = size * (worker_id + 1) // 2
        for _ in range(steps):
            for index in range(start, end):
                if index == 0 or index == size - 1:
                    destination[index] = source[index]
                else:
                    destination[index] = (
                        source[index - 1] + 2 * source[index]
                        + source[index + 1]
                    ) // 4
            barrier.wait(timeout=30)
            source, destination = destination, source

    try:
        threads = [
            threading.Thread(target=worker, args=(worker_id,))
            for worker_id in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError("SharedMemory smoke thread timed out.")
        final = first if steps % 2 == 0 else second
        return bytes(final.buf[:size])
    finally:
        first.close()
        second.close()
        first.unlink()
        second.unlink()


def task4_runs(seed):
    count = 32
    schedule_calls = {
        "static": [
            (
                task4_granularity.static_block,
                (0, count // 2, seed, count),
            ),
            (
                task4_granularity.static_block,
                (count // 2, count, seed, count),
            ),
        ],
        "medium": [
            (task4_granularity.compute_item, (index, seed, count))
            for index in range(count)
        ],
        "fine": [
            (task4_granularity.compute_item, (index, seed, count))
            for index in range(count)
        ],
    }
    results = []
    for mode, calls in schedule_calls.items():
        def execute(mode=mode, calls=calls):
            with ProcessPoolExecutor(max_workers=2) as executor:
                chunksize = 1 if mode == "fine" else (
                    4 if mode == "medium" else 1
                )
                outputs = list(
                    executor.map(invoke, calls, chunksize=chunksize)
                )
            if mode == "static":
                outputs = [item for block in outputs for item in block]
            return sorted(outputs)

        results.append(measured_run(f"task4_{mode}_p2", execute))
    if len({run["output_sha256"] for run in results}) != 1:
        raise RuntimeError("Task 4 scheduling outputs differ.")
    return results


def main():
    seed = machine_seed()
    runs, task1_reference_hash = task1_runs(seed)

    size = 96
    steps = 6
    task2_reference = measured_run(
        "task2_serial_reference",
        lambda: task2_ipc.serial_stencil(size, steps, seed),
    )
    task2_ipc_run = measured_run(
        "task2_pool_ipc_p2",
        lambda: ipc_stencil(size, steps, seed),
    )
    task3_run = measured_run(
        "task3_shared_memory_threaded_kernel_p2",
        lambda: shared_stencil_threaded(size, steps, seed),
    )
    stencil_hashes = {
        task2_reference["output_sha256"],
        task2_ipc_run["output_sha256"],
        task3_run["output_sha256"],
    }
    if len(stencil_hashes) != 1:
        raise RuntimeError("Task 2 and Task 3 stencil output hashes differ.")
    runs.extend((task2_reference, task2_ipc_run, task3_run))

    task4 = task4_runs(seed)
    runs.extend(task4)
    for run in runs:
        run.pop("output", None)

    report = {
        "classification": (
            "SMOKE ONLY - NOT SUBMISSION BENCHMARK EVIDENCE"
        ),
        "scope": (
            "Small functional workloads, not calibrated worker-scaling "
            "trials. Task 3 checks SharedMemory with threads, not process "
            "workers. These results do not meet the 7,000-second requirement."
        ),
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "platform": platform.platform(),
        "python": sys.version,
        "seed_sha256": hashlib.sha256(str(seed).encode("ascii")).hexdigest(),
        "resource_telemetry": (
            "Not recorded: standard Windows Python does not provide the "
            "resource module required by the assignment."
        ),
        "workload": {
            "task1_units": 64,
            "task2_domain_size": size,
            "task2_steps": steps,
            "task4_items": 32,
            "workers": 2,
        },
        "checks": {
            "task1_thread_and_process_match_serial_reference": all(
                run["output_sha256"] == task1_reference_hash for run in runs[:2]
            ),
            "task2_ipc_and_task3_shared_memory_match_serial": (
                len(stencil_hashes) == 1
            ),
            "task4_scheduling_modes_match": len(
                {run["output_sha256"] for run in task4}
            )
            == 1,
        },
        "runs": runs,
        "total_recorded_smoke_wall_seconds": sum(
            run["wall_ns"] for run in runs
        )
        / 1e9,
    }
    os.makedirs("logs", exist_ok=True)
    with open(
        "logs/smoke_outputs.json", "w", encoding="utf-8", newline="\n"
    ) as output:
        json.dump(report, output, indent=2, sort_keys=True)
        output.write("\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
