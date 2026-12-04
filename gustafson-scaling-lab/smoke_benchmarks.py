import hashlib
import json
import os
import platform
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import shared_memory

import task1_mc
import task2_membw
import task3_serial_dom
import task4_nbody_weak
from lab_common import machine_seed


def measure(name, function):
    wall_started = time.perf_counter_ns()
    cpu_started = time.process_time_ns()
    output = function()
    elapsed_ns = time.perf_counter_ns() - wall_started
    process_time_ns = time.process_time_ns() - cpu_started
    if isinstance(output, str):
        digest = output
    elif isinstance(output, bytes):
        digest = hashlib.sha256(output).hexdigest()
    else:
        encoded = json.dumps(
            output, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        digest = hashlib.sha256(encoded).hexdigest()
    return {
        "name": name,
        "wall_ns": elapsed_ns,
        "process_time_ns": process_time_ns,
        "output_sha256": digest,
    }


def run_nbody_shared(seed, particles, steps, workers):
    initial = task4_nbody_weak.initial_state(seed, particles)
    size = len(initial) * initial.itemsize
    first = shared_memory.SharedMemory(create=True, size=size)
    second = shared_memory.SharedMemory(create=True, size=size)
    first.buf[:] = initial.tobytes()
    second.buf[:] = initial.tobytes()
    barrier = threading.Barrier(workers)

    def worker(worker_id):
        source = memoryview(first.buf).cast("d")
        destination = memoryview(second.buf).cast("d")
        start = particles * worker_id // workers
        end = particles * (worker_id + 1) // workers
        for _ in range(steps):
            values = task4_nbody_weak._advance_chunk(start, end, source)
            offset = 6 * start
            destination[offset : offset + len(values)] = values
            barrier.wait(timeout=30)
            source, destination = destination, source
        del source, destination

    try:
        threads = [
            threading.Thread(target=worker, args=(worker_id,))
            for worker_id in range(workers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError("N-body shared-memory smoke worker timed out.")
        final = first if steps % 2 == 0 else second
        return bytes(final.buf[:size])
    finally:
        first.close()
        second.close()
        first.unlink()
        second.unlink()


def main():
    seed = machine_seed(0, "gustafson-smoke")
    records = []

    records.append(
        measure(
            "task1_monte_carlo_smoke",
            lambda: [
                task1_mc.integrate(seed + worker, 5000)
                for worker in range(2)
            ],
        )
    )
    records.append(
        measure(
            "task2_memory_stream_smoke",
            lambda: [
                task2_membw.stream_transform(seed + worker, 1024)
                for worker in range(2)
            ],
        )
    )
    records.append(
        measure(
            "task3_serial_aggregation_smoke",
            lambda: task3_serial_dom.merge_and_hash(
                [
                    task3_serial_dom.generate_candidates(seed + worker, 16000)
                    for worker in range(2)
                ]
            ),
        )
    )

    particles = 32
    steps = 5
    reference = task4_nbody_weak.initial_state(seed, particles)
    for _ in range(steps):
        reference = task4_nbody_weak._advance_chunk(0, particles, reference)
    reference_bytes = reference.tobytes()
    reference_record = measure(
        "task4_nbody_partitioned_reference_smoke",
        lambda: reference_bytes,
    )
    shared_record = measure(
        "task4_nbody_shared_memory_threaded_kernel_smoke",
        lambda: run_nbody_shared(seed, particles, steps, 2),
    )
    if reference_record["output_sha256"] != shared_record["output_sha256"]:
        raise RuntimeError("N-body reference and SharedMemory smoke hashes differ.")
    records.extend((reference_record, shared_record))

    result = {
        "classification": (
            "KERNEL SMOKE ONLY - NOT SUBMISSION BENCHMARK EVIDENCE"
        ),
        "scope": (
            "Small kernel checks, not calibrated worker-scaling trials. "
            "Task 4 compares the N-body kernel with a threaded SharedMemory "
            "barrier check; it does not measure process-level IPC."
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
            "task1_samples_per_worker": 5000,
            "task2_elements_per_worker": 1024,
            "task2_passes": task2_membw.PASSES,
            "task3_candidates_per_worker": 16000,
            "task4_particles": particles,
            "task4_steps": steps,
            "task4_shared_workers": 2,
        },
        "checks": {
            "task4_reference_matches_shared_memory": True,
            "all_outputs_have_sha256": all(
                len(record["output_sha256"]) == 64 for record in records
            ),
        },
        "runs": records,
        "total_recorded_smoke_wall_seconds": sum(
            record["wall_ns"] for record in records
        )
        / 1e9,
    }
    os.makedirs("logs", exist_ok=True)
    with open(
        "logs/smoke_outputs.json", "w", encoding="utf-8", newline="\n"
    ) as output:
        json.dump(result, output, indent=2, sort_keys=True)
        output.write("\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
